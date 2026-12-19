from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import psutil

from app.comparator import compare_outputs, compare_outputs_tokens, read_file_preview
from app.models import (
    AppConfig,
    CompileResult,
    CustomRunResult,
    TestCaseInfo,
    TestCaseResult,
    Verdict,
)


MAX_CHILD_OUTPUT_BYTES = 32 * 1024 * 1024  # 32 MB stdout+stderr cap
_SAFE_ENV_KEYS = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "OS",
    "TEMP",
    "TMP",
    "TMPDIR",
    "SystemDrive",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "LANG",
    "LC_ALL",
)
_WINDOWS_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})


def _build_sandboxed_env(build_dir: Path, *, include_pythonpath: bool = True) -> dict[str, str]:
    """Builds a minimal environment without leaking host credentials or arbitrary env vars."""
    env: dict[str, str] = {}
    for key in _SAFE_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env["PYTHONUNBUFFERED"] = "1"
    if include_pythonpath and os.name == "nt":
        env["PYTHONPATH"] = str(build_dir.resolve())
    return env


def load_config(config_path: Optional[Path] = None) -> AppConfig:
    """
    Loads application configuration from config.json with fallback defaults.
    Searches standard project locations if config_path is not specified.
    """
    if config_path is None:
        candidates = [
            Path(__file__).resolve().parent.parent / "config.json",
            Path.cwd() / "config.json",
            Path.cwd() / "local-cp-judge" / "config.json",
        ]
        for c in candidates:
            if c.exists() and c.is_file():
                config_path = c
                break

    if config_path and config_path.exists():
        try:
            data = json.loads(config_path.read_text(encoding="utf-8", errors="replace"))
            return AppConfig(**data)
        except Exception:
            pass

    return AppConfig()


def _resolve_python_command(configured_cmd: str) -> str:
    """Resolves Python command across Windows, macOS, and Linux (falling back to python3 / sys.executable)."""
    cmd = (configured_cmd or "python").strip()
    if shutil.which(cmd):
        return cmd
    if cmd in ("python", "python3"):
        if sys.executable and Path(sys.executable).exists():
            return sys.executable
        if shutil.which("python3"):
            return "python3"
    return cmd


def _resolve_cpp_command(configured_cmd: str) -> str:
    """Resolves C++ compiler across platforms (falling back to clang++ on macOS/POSIX if g++ is absent)."""
    cmd = (configured_cmd or "g++").strip()
    if shutil.which(cmd):
        return cmd
    if cmd == "g++" and shutil.which("clang++"):
        return "clang++"
    return cmd


def check_toolchains(config: Optional[AppConfig | dict] = None) -> dict[str, dict[str, Any]]:
    """
    Verifies availability of cpp, python, javac, and java across Windows, macOS, and Linux.
    Returns status map with resolved paths and version strings.
    """
    if config is None:
        cfg = load_config()
    elif isinstance(config, dict):
        cfg = AppConfig(**config)
    else:
        cfg = config

    tools = {
        "cpp": (_resolve_cpp_command(cfg.cpp_cmd), ["--version"]),
        "python": (_resolve_python_command(cfg.python_cmd), ["--version"]),
        "java": (cfg.javac_cmd, ["-version"]),
        "java_runtime": (cfg.java_cmd, ["-version"]),
    }

    report: dict[str, dict[str, Any]] = {}
    for key, (cmd, version_flag) in tools.items():
        resolved_path = shutil.which(cmd) or (str(Path(cmd).resolve()) if Path(cmd).exists() else None)
        available = resolved_path is not None
        version_str = ""

        if available:
            try:
                res = subprocess.run(
                    [resolved_path] + version_flag,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=3,
                )
                output = (res.stdout or res.stderr or "").strip()
                version_str = output.splitlines()[0] if output else "Available"
            except Exception as e:
                version_str = f"Error querying version: {e}"

        report[key] = {
            "command": cmd,
            "available": available,
            "path": resolved_path or "",
            "version": version_str,
        }

    return report


def kill_process_tree(pid: int) -> None:
    """
    Uses psutil.Process(pid) to kill all child processes and the parent process,
    then calls psutil.wait_procs(..., timeout=1.0) so Windows immediately releases
    file locks on output files.
    """
    try:
        parent = psutil.Process(pid)
        children = parent.children(recursive=True)
        for child in children:
            try:
                child.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        try:
            parent.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

        # Wait for processes to exit so Windows cleanly releases file handles
        psutil.wait_procs(children + [parent], timeout=1.0)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    except Exception:
        pass


def ensure_windows_python_shims(build_dir: Path) -> None:
    """
    Writes a sitecustomize.py shim inside build_dir to guard against Windows-specific
    crashes in competitive programming submissions (such as threading.stack_size(1 << 29)
    which is allowed on Linux/macOS but throws ValueError on Windows).
    """
    if os.name == "nt":
        sitecustomize_path = build_dir / "sitecustomize.py"
        shim_code = (
            "import threading\n"
            "_orig_ss = threading.stack_size\n"
            "def _safe_stack_size(size=0):\n"
            "    try:\n"
            "        return _orig_ss(size)\n"
            "    except ValueError:\n"
            "        return _orig_ss(1 << 26)\n"
            "threading.stack_size = _safe_stack_size\n"
        )
        try:
            if not sitecustomize_path.exists() or sitecustomize_path.read_text(encoding="utf-8", errors="replace") != shim_code:
                sitecustomize_path.write_text(shim_code, encoding="utf-8")
        except Exception:
            pass


def compile_source(
    source_path: Path,
    lang: str,
    build_dir: Path,
    memory_limit_mb: int = 1024,
    config: Optional[AppConfig | dict] = None,
) -> CompileResult:
    """
    Compiles or syntax-checks source code for Python or Java.
    Clears old artifacts in build_dir.
    Returns CompileResult with success flag, resolved run_cmd, error diagnostics, and timing.
    """
    if config is None:
        cfg = load_config()
    elif isinstance(config, dict):
        cfg = AppConfig(**config)
    else:
        cfg = config

    build_dir.mkdir(parents=True, exist_ok=True)
    ensure_windows_python_shims(build_dir)

    # Clean old compilation artifacts (preserve sitecustomize.py)
    for pattern in ("solution.exe", "solution", "*.class", "actual.out", "stderr.txt"):
        for old_file in build_dir.glob(pattern):
            try:
                old_file.unlink()
            except OSError:
                pass

    lang_lower = lang.lower()
    start_time = time.perf_counter()

    if lang_lower in ("cpp", "c++"):
        exe_name = "solution.exe" if os.name == "nt" else "solution"
        exe_path = build_dir / exe_name
        cpp_cmd = _resolve_cpp_command(cfg.cpp_cmd)
        compile_cmd = [
            cpp_cmd,
            "-O2",
            cfg.cpp_std,
            "-pipe",
            str(source_path.resolve()),
            "-o",
            str(exe_path.resolve()),
        ]
        try:
            res = subprocess.run(
                compile_cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=_build_sandboxed_env(build_dir, include_pythonpath=False),
                timeout=30,
            )
            elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)

            if res.returncode != 0:
                return CompileResult(
                    success=False,
                    error=res.stderr or res.stdout,
                    compile_time_ms=elapsed_ms,
                )

            return CompileResult(
                success=True,
                run_cmd=[str(exe_path.resolve())],
                binary_path=str(exe_path.resolve()),
                compile_time_ms=elapsed_ms,
            )
        except subprocess.TimeoutExpired:
            return CompileResult(
                success=False,
                error="C++ compilation timed out after 30 seconds.",
                compile_time_ms=30000.0,
            )
        except Exception as e:
            return CompileResult(
                success=False,
                error=f"C++ compilation error: {e}",
                compile_time_ms=round((time.perf_counter() - start_time) * 1000.0, 2),
            )

    elif lang_lower in ("python", "py"):
        # Syntax check using py_compile to catch CE before judging test cases
        py_cmd = _resolve_python_command(cfg.python_cmd)
        compile_cmd = [py_cmd, "-m", "py_compile", str(source_path.resolve())]

        try:
            res = subprocess.run(
                compile_cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=_build_sandboxed_env(build_dir, include_pythonpath=False),
                timeout=15,
            )
            elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)

            if res.returncode != 0:
                return CompileResult(
                    success=False,
                    error=res.stderr or res.stdout,
                    compile_time_ms=elapsed_ms,
                )

            run_cmd = [py_cmd, "-u", str(source_path.resolve())]
            return CompileResult(
                success=True,
                run_cmd=run_cmd,
                binary_path=str(source_path.resolve()),
                compile_time_ms=elapsed_ms,
            )
        except subprocess.TimeoutExpired:
            return CompileResult(
                success=False,
                error="Python syntax check timed out after 15 seconds.",
                compile_time_ms=15000.0,
            )
        except Exception as e:
            return CompileResult(
                success=False,
                error=f"Python syntax check error: {e}",
                compile_time_ms=round((time.perf_counter() - start_time) * 1000.0, 2),
            )

    elif lang_lower == "java":
        # Extract public class name from Java source (default to Main)
        try:
            code_text = source_path.read_text(encoding="utf-8", errors="replace")
            match = re.search(r'public\s+class\s+([A-Za-z_][A-Za-z0-9_]*)', code_text)
            class_name = match.group(1) if match else "Main"
            if class_name.upper() in _WINDOWS_RESERVED_NAMES:
                class_name = "Main"
        except Exception:
            class_name = "Main"

        resolved_build = build_dir.resolve()
        target_java = (resolved_build / f"{class_name}.java").resolve()
        if not target_java.is_relative_to(resolved_build):
            raise ValueError("Invalid Java class target path.")
        if source_path.resolve() != target_java:
            shutil.copy2(source_path, target_java)

        compile_cmd = [
            cfg.javac_cmd,
            "-encoding",
            "UTF-8",
            "-d",
            str(build_dir.resolve()),
            str(target_java.resolve()),
        ]

        try:
            res = subprocess.run(
                compile_cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=_build_sandboxed_env(build_dir, include_pythonpath=False),
                timeout=30,
            )
            elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)

            if res.returncode != 0:
                return CompileResult(
                    success=False,
                    error=res.stderr or res.stdout,
                    compile_time_ms=elapsed_ms,
                )

            run_cmd = [
                cfg.java_cmd,
                f"-Xmx{memory_limit_mb}m",
                "-Xss64m",
                "-cp",
                str(build_dir.resolve()),
                class_name,
            ]
            class_file = build_dir / f"{class_name}.class"
            return CompileResult(
                success=True,
                run_cmd=run_cmd,
                binary_path=str(class_file.resolve()) if class_file.exists() else None,
                compile_time_ms=elapsed_ms,
            )
        except subprocess.TimeoutExpired:
            return CompileResult(
                success=False,
                error="Java compilation timed out after 30 seconds.",
                compile_time_ms=30000.0,
            )
        except Exception as e:
            return CompileResult(
                success=False,
                error=f"Java compilation error: {e}",
                compile_time_ms=round((time.perf_counter() - start_time) * 1000.0, 2),
            )

    else:
        return CompileResult(
            success=False,
            error=f"Unsupported language: '{lang}' (supported: 'python', 'java', 'cpp')",
            compile_time_ms=0.0,
        )


def _execute_sandboxed_command(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    stdin_path: Optional[Path],
    stdout_path: Path,
    stderr_path: Path,
    time_limit_sec: float,
    memory_limit_mb: int,
    max_output_bytes: int = MAX_CHILD_OUTPUT_BYTES,
) -> tuple[Optional[int], float, float, bool, bool, bool]:
    """
    Executes a subprocess with redirected disk files (no pipe deadlocks or RAM bloat),
    Windows process-group isolation, and polling TLE/MLE/output-limit enforcement.
    Guarantees all child file handles are closed cleanly before returning.
    """
    stdin_file = open(stdin_path, "rb") if stdin_path is not None else None
    stdout_file = open(stdout_path, "wb")
    stderr_file = open(stderr_path, "wb")

    peak_rss = 0
    timed_out = False
    memory_exceeded = False
    output_exceeded = False
    proc = None
    start_time = time.perf_counter()

    popen_kwargs: dict[str, Any] = {
        "stdin": stdin_file if stdin_file is not None else subprocess.DEVNULL,
        "stdout": stdout_file,
        "stderr": stderr_file,
        "cwd": str(cwd.resolve()),
        "env": env,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen(cmd, **popen_kwargs)

        try:
            ps_proc = psutil.Process(proc.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            ps_proc = None

        while proc.poll() is None:
            elapsed = time.perf_counter() - start_time
            if elapsed > time_limit_sec:
                timed_out = True
                kill_process_tree(proc.pid)
                break

            try:
                out_bytes = os.fstat(stdout_file.fileno()).st_size + os.fstat(stderr_file.fileno()).st_size
                if out_bytes > max_output_bytes:
                    output_exceeded = True
                    kill_process_tree(proc.pid)
                    break
            except OSError:
                pass

            if ps_proc:
                try:
                    rss = ps_proc.memory_info().rss
                    for child in ps_proc.children(recursive=True):
                        try:
                            rss += child.memory_info().rss
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            pass

                    if rss > peak_rss:
                        peak_rss = rss

                    if peak_rss > memory_limit_mb * 1024 * 1024:
                        memory_exceeded = True
                        kill_process_tree(proc.pid)
                        break
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

            time.sleep(0.01)

    finally:
        # Guarantee all child file handles are closed on Windows
        if stdin_file is not None:
            stdin_file.close()
        stdout_file.close()
        stderr_file.close()

        if proc is not None and proc.poll() is None:
            kill_process_tree(proc.pid)

    elapsed_sec = time.perf_counter() - start_time
    time_ms = round(elapsed_sec * 1000.0, 2)
    memory_mb = round(peak_rss / (1024 * 1024), 2)
    returncode = proc.returncode if proc is not None else None
    return returncode, time_ms, memory_mb, timed_out, memory_exceeded, output_exceeded


def run_custom_checker(
    checker_cmd: list[str],
    in_path: Path,
    ans_path: Optional[Path],
    actual_out_path: Path,
    build_dir: Path,
    *,
    convention: str = "standard",
    timeout_sec: float = 5.0,
    memory_limit_mb: int = 512,
    max_preview_bytes: int = 500,
    checker_build_dir: Optional[Path] = None,
) -> tuple[bool, str]:
    """
    Runs a compiled/validated custom special judge inside an isolated work directory.
    Supports 'standard' (argv: [in, ans, out], exit 0=AC) and
    'domjudge' (argv: [in, ans, feedback_dir], stdin=out, exit 42=AC / 43=WA).
    """
    checker_work_dir = build_dir / f"chk_{uuid.uuid4().hex[:10]}"
    checker_work_dir.mkdir(parents=True, exist_ok=True)
    chk_stdout = checker_work_dir / "checker.out"
    chk_stderr = checker_work_dir / "checker.err"
    feedback_dir = checker_work_dir / "feedback"
    norm_conv = (convention or "standard").strip().lower()

    try:
        if ans_path is not None and Path(ans_path).exists():
            effective_ans = Path(ans_path).resolve()
        else:
            effective_ans = checker_work_dir / "empty.ans"
            effective_ans.write_text("", encoding="utf-8")

        if norm_conv == "domjudge":
            feedback_dir.mkdir(parents=True, exist_ok=True)
            cmd = list(checker_cmd) + [
                str(in_path.resolve()),
                str(effective_ans),
                str(feedback_dir.resolve()),
            ]
            stdin_arg: Optional[Path] = actual_out_path
        else:
            cmd = list(checker_cmd) + [
                str(in_path.resolve()),
                str(effective_ans),
                str(actual_out_path.resolve()),
            ]
            stdin_arg = None

        env_dir = checker_build_dir or build_dir
        ensure_windows_python_shims(env_dir)
        env = _build_sandboxed_env(env_dir, include_pythonpath=True)

        returncode, _, _, timed_out, memory_exceeded, output_exceeded = _execute_sandboxed_command(
            cmd,
            cwd=checker_work_dir,
            env=env,
            stdin_path=stdin_arg,
            stdout_path=chk_stdout,
            stderr_path=chk_stderr,
            time_limit_sec=timeout_sec,
            memory_limit_mb=memory_limit_mb,
        )

        if timed_out:
            return False, f"Custom Checker Time Limit Exceeded (> {timeout_sec}s)"
        if memory_exceeded:
            return False, f"Custom Checker Memory Limit Exceeded (> {memory_limit_mb} MB)"
        if output_exceeded:
            return False, "Custom Checker Output Limit Exceeded"

        msg = ""
        feedback_candidates = []
        if norm_conv == "domjudge":
            feedback_candidates.extend([
                feedback_dir / "judgemessage.txt",
                feedback_dir / "judgeerror.txt",
            ])
        feedback_candidates.extend([chk_stderr, chk_stdout])

        cap = min(max_preview_bytes, 400)
        for cand in feedback_candidates:
            if cand.exists() and cand.is_file():
                preview = " ".join(read_file_preview(cand, cap).splitlines()).strip()
                if preview:
                    msg = preview
                    break

        if norm_conv == "domjudge":
            if returncode == 42:
                return True, f"Accepted (DOMjudge Checker): {msg}" if msg else "Accepted (DOMjudge Checker)"
            if returncode == 43:
                return False, f"Wrong Answer (DOMjudge Checker): {msg}" if msg else "Wrong Answer (DOMjudge Checker)"
            code_str = str(returncode) if returncode is not None else "unknown"
            return False, (
                f"Checker Failed (DOMjudge exit {code_str}, expected 42/43)"
                + (f": {msg}" if msg else "")
            )

        if returncode == 0:
            return True, f"Accepted (Custom Checker): {msg}" if msg else "Accepted (Custom Checker)"
        code_str = str(returncode) if returncode is not None else "unknown"
        return False, f"Wrong Answer (Checker exit {code_str})" + (f": {msg}" if msg else "")
    finally:
        shutil.rmtree(checker_work_dir, ignore_errors=True)


def run_single_test(
    run_cmd: list[str],
    test_case: TestCaseInfo,
    build_dir: Path,
    time_limit_sec: float = 2.0,
    memory_limit_mb: int = 1024,
    max_preview_bytes: int = 500,
    compare_mode: str = "exact",
    abs_tol: Optional[float] = None,
    rel_tol: Optional[float] = None,
    case_sensitive: bool = True,
    checker_cmd: Optional[list[str]] = None,
    checker_convention: str = "standard",
    checker_build_dir: Optional[Path] = None,
) -> TestCaseResult:
    """
    Executes a compiled binary / script against a single test case input file.
    Streams stdin from test_case.in_path directly, pipes stdout and stderr to temporary files.
    Enforces time and peak RSS memory watchdog via psutil.
    Guarantees child process termination on TLE/MLE and closes file handles safely.
    Compares output using exact, token/float tolerance, or custom checker mode.
    """
    build_dir.mkdir(parents=True, exist_ok=True)
    ensure_windows_python_shims(build_dir)

    safe_id = re.sub(r'[^a-zA-Z0-9_\-]', '_', f"{test_case.suite}_{test_case.name}_{uuid.uuid4().hex[:6]}")
    actual_out_path = build_dir / f"actual_{safe_id}.out"
    stderr_path = build_dir / f"stderr_{safe_id}.txt"

    if actual_out_path.exists():
        try:
            actual_out_path.unlink()
        except OSError:
            pass

    if stderr_path.exists():
        try:
            stderr_path.unlink()
        except OSError:
            pass

    env = _build_sandboxed_env(build_dir, include_pythonpath=True)
    returncode, time_ms, memory_mb, timed_out, memory_exceeded, output_exceeded = _execute_sandboxed_command(
        run_cmd,
        cwd=build_dir,
        env=env,
        stdin_path=Path(test_case.in_path),
        stdout_path=actual_out_path,
        stderr_path=stderr_path,
        time_limit_sec=time_limit_sec,
        memory_limit_mb=memory_limit_mb,
    )

    # Read previews (keep data file previews compact, preserve full runtime stderr tracebacks up to 8 KB)
    max_stderr_bytes = max(max_preview_bytes, 8192)
    input_preview = read_file_preview(Path(test_case.in_path), max_preview_bytes)
    expected_preview = read_file_preview(Path(test_case.ans_path), max_preview_bytes) if test_case.ans_path else ""
    actual_preview = read_file_preview(actual_out_path, max_preview_bytes)
    stderr_preview = read_file_preview(stderr_path, max_stderr_bytes)

    # Determine verdict
    if timed_out:
        verdict = Verdict.TLE.value
        diff_message = f"Time Limit Exceeded (> {time_limit_sec}s)"
    elif memory_exceeded:
        verdict = Verdict.MLE.value
        diff_message = f"Memory Limit Exceeded (> {memory_limit_mb} MB)"
    elif output_exceeded:
        verdict = Verdict.RE.value
        diff_message = f"Output Limit Exceeded (> {MAX_CHILD_OUTPUT_BYTES // (1024 * 1024)} MB)"
    elif returncode is None or returncode != 0:
        verdict = Verdict.RE.value
        code = returncode if returncode is not None else -1
        diff_message = f"Runtime Error (Exit Code {code})"
    else:
        mode = (compare_mode or "exact").strip().lower()
        if mode == "custom" and checker_cmd:
            is_match, diff_msg = run_custom_checker(
                checker_cmd,
                Path(test_case.in_path),
                Path(test_case.ans_path) if test_case.ans_path else None,
                actual_out_path,
                build_dir,
                convention=checker_convention,
                max_preview_bytes=max_preview_bytes,
                checker_build_dir=checker_build_dir,
            )
            verdict = Verdict.AC.value if is_match else Verdict.WA.value
            diff_message = diff_msg
        elif test_case.ans_path and Path(test_case.ans_path).exists():
            if mode == "float":
                eff_abs = abs_tol if abs_tol is not None else 1e-6
                eff_rel = rel_tol if rel_tol is not None else 1e-6
                is_match, diff_msg = compare_outputs_tokens(
                    actual_out_path,
                    Path(test_case.ans_path),
                    abs_tol=eff_abs,
                    rel_tol=eff_rel,
                    case_sensitive=case_sensitive,
                )
            elif mode == "tokens" or not case_sensitive:
                is_match, diff_msg = compare_outputs_tokens(
                    actual_out_path,
                    Path(test_case.ans_path),
                    abs_tol=abs_tol,
                    rel_tol=rel_tol,
                    case_sensitive=case_sensitive,
                )
            else:
                is_match, diff_msg = compare_outputs(actual_out_path, Path(test_case.ans_path))
            verdict = Verdict.AC.value if is_match else Verdict.WA.value
            diff_message = diff_msg
        else:
            verdict = Verdict.AC.value
            diff_message = "Accepted (no answer file specified)"

    try:
        if actual_out_path.exists():
            actual_out_path.unlink()
        if stderr_path.exists():
            stderr_path.unlink()
    except OSError:
        pass

    return TestCaseResult(
        test_name=test_case.name,
        suite=test_case.suite,
        description=test_case.description,
        verdict=verdict,
        time_ms=time_ms,
        memory_mb=memory_mb,
        input_size_bytes=test_case.input_size_bytes,
        input_preview=input_preview,
        expected_preview=expected_preview,
        actual_preview=actual_preview,
        stderr_preview=stderr_preview,
        diff_message=diff_message,
    )


def run_custom_input(
    run_cmd: list[str],
    custom_input: str,
    build_dir: Path,
    time_limit_sec: float = 2.0,
    memory_limit_mb: int = 1024,
    max_preview_bytes: int = 500,
) -> CustomRunResult:
    """
    Executes compiled code against arbitrary custom standard input text.
    Returns CustomRunResult with verdict, execution time, memory, stdout, and stderr.
    """
    build_dir.mkdir(parents=True, exist_ok=True)
    ensure_windows_python_shims(build_dir)

    run_id = uuid.uuid4().hex[:12]
    custom_in_path = build_dir / f"custom_{run_id}.in"
    actual_out_path = build_dir / f"custom_{run_id}.out"
    stderr_path = build_dir / f"custom_{run_id}.err"

    custom_in_path.write_text(custom_input, encoding="utf-8", errors="replace")

    env = _build_sandboxed_env(build_dir, include_pythonpath=True)
    returncode, time_ms, memory_mb, timed_out, memory_exceeded, output_exceeded = _execute_sandboxed_command(
        run_cmd,
        cwd=build_dir,
        env=env,
        stdin_path=custom_in_path,
        stdout_path=actual_out_path,
        stderr_path=stderr_path,
        time_limit_sec=time_limit_sec,
        memory_limit_mb=memory_limit_mb,
    )

    max_stderr_bytes = max(max_preview_bytes, 8192)
    stdout_preview = read_file_preview(actual_out_path, max_preview_bytes)
    stderr_preview = read_file_preview(stderr_path, max_stderr_bytes)

    for tmp_path in (custom_in_path, actual_out_path, stderr_path):
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass

    if timed_out:
        verdict = Verdict.TLE.value
    elif memory_exceeded:
        verdict = Verdict.MLE.value
    elif output_exceeded:
        verdict = Verdict.RE.value
        stderr_preview = (stderr_preview + f"\n[Output Limit Exceeded: > {MAX_CHILD_OUTPUT_BYTES // (1024 * 1024)} MB]").strip()
    elif returncode is None or returncode != 0:
        verdict = Verdict.RE.value
    else:
        verdict = Verdict.AC.value

    return CustomRunResult(
        verdict=verdict,
        time_ms=time_ms,
        memory_mb=memory_mb,
        stdout_preview=stdout_preview,
        stderr_preview=stderr_preview,
        exit_code=returncode if returncode is not None else -1,
    )
