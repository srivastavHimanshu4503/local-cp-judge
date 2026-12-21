from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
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
MAX_INTERACTIVE_TRANSCRIPT_LINES = 200
MAX_INTERACTIVE_TRANSCRIPT_BYTES = 4096
MAX_INTERACTIVE_LINE_CHARS = 240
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


def _sample_process_tree_rss(ps_proc: Optional[psutil.Process]) -> int:
    """Returns total RSS in bytes across ps_proc and its recursive children."""
    if ps_proc is None:
        return 0
    try:
        rss = ps_proc.memory_info().rss
        for child in ps_proc.children(recursive=True):
            try:
                rss += child.memory_info().rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        return rss
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return 0


def _close_stream_quietly(stream: Any) -> None:
    if stream is None:
        return
    try:
        stream.close()
    except OSError:
        pass
    except ValueError:
        pass


def run_interactive_test(
    run_cmd: list[str],
    interactor_cmd: list[str],
    test_case: TestCaseInfo,
    build_dir: Path,
    *,
    convention: str = "standard",
    time_limit_sec: float = 2.0,
    memory_limit_mb: int = 1024,
    interactor_memory_limit_mb: int = 512,
    max_preview_bytes: int = 500,
    interactor_build_dir: Optional[Path] = None,
) -> TestCaseResult:
    """
    Executes a solution and an interactor bidirectionally via relay threads.
    - Enforces independent time/memory limits for solution and interactor.
    - Detects deadlock / missing flush() via idleness timeout and terminates both process trees.
    - Records a bounded [I->S] / [S->I] interaction transcript without holding full files in RAM.
    - Supports 'standard' (argv: [in, ans], exit 0=AC) and
      'domjudge' (argv: [in, ans, feedback_dir], exit 42=AC / 43=WA).
    """
    build_dir.mkdir(parents=True, exist_ok=True)
    ensure_windows_python_shims(build_dir)

    int_env_dir = interactor_build_dir or build_dir
    ensure_windows_python_shims(int_env_dir)

    work_dir = build_dir / f"int_{uuid.uuid4().hex[:10]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    feedback_dir = work_dir / "feedback"
    sol_stderr_path = work_dir / "sol.err"
    int_stderr_path = work_dir / "int.err"
    norm_conv = (convention or "standard").strip().lower()

    sol_tl = max(float(time_limit_sec), 0.1)
    int_tl = max(sol_tl + 3.0, 5.0)
    idle_limit = max(sol_tl, 2.0)

    sol_proc: Optional[subprocess.Popen] = None
    int_proc: Optional[subprocess.Popen] = None
    sol_stderr_file = None
    int_stderr_file = None
    t_sol_to_int: Optional[threading.Thread] = None
    t_int_to_sol: Optional[threading.Thread] = None

    lock = threading.Lock()
    state: dict[str, Any] = {
        "total_bytes": 0,
        "last_activity": time.perf_counter(),
        "output_exceeded": False,
        "transcript_lines": [],
        "transcript_bytes": 0,
        "transcript_truncated": False,
        "sol_lines": [],
        "sol_bytes": 0,
    }

    def _record_line(direction: str, raw_text: str) -> None:
        cleaned = raw_text.replace("\r", "")
        if len(cleaned) > MAX_INTERACTIVE_LINE_CHARS:
            cleaned = cleaned[:MAX_INTERACTIVE_LINE_CHARS] + "..."
        entry = f"[{direction}] {cleaned}"
        encoded_len = len(entry.encode("utf-8", errors="replace")) + 1
        with lock:
            if not state["transcript_truncated"]:
                if (
                    len(state["transcript_lines"]) >= MAX_INTERACTIVE_TRANSCRIPT_LINES
                    or state["transcript_bytes"] + encoded_len > MAX_INTERACTIVE_TRANSCRIPT_BYTES
                ):
                    state["transcript_truncated"] = True
                else:
                    state["transcript_lines"].append(entry)
                    state["transcript_bytes"] += encoded_len
            if direction == "S->I" and state["sol_bytes"] < max_preview_bytes:
                sol_lines: list[str] = state["sol_lines"]
                sol_lines.append(cleaned)
                state["sol_bytes"] += len(cleaned) + 1

    def _relay(src: Any, dst: Any, direction: str) -> None:
        pending = bytearray()
        try:
            while True:
                chunk = src.read(4096)
                if not chunk:
                    break
                with lock:
                    state["last_activity"] = time.perf_counter()
                    state["total_bytes"] += len(chunk)
                    if state["total_bytes"] > MAX_CHILD_OUTPUT_BYTES:
                        state["output_exceeded"] = True
                        break

                # Forward immediately to avoid interactive buffering deadlocks
                view = memoryview(chunk)
                written = 0
                while written < len(view):
                    n = dst.write(view[written:])
                    if n is None or n <= 0:
                        raise BrokenPipeError("Peer pipe closed during write")
                    written += n
                try:
                    dst.flush()
                except (OSError, ValueError):
                    pass

                # Parse into bounded transcript lines
                pending.extend(chunk)
                while True:
                    nl_idx = pending.find(b"\n")
                    if nl_idx == -1:
                        if len(pending) > MAX_INTERACTIVE_LINE_CHARS * 2:
                            text = pending[:MAX_INTERACTIVE_LINE_CHARS].decode("utf-8", errors="replace")
                            del pending[:MAX_INTERACTIVE_LINE_CHARS]
                            _record_line(direction, text + "...")
                        break
                    line_bytes = bytes(pending[:nl_idx])
                    del pending[: nl_idx + 1]
                    _record_line(direction, line_bytes.decode("utf-8", errors="replace"))
        except (BrokenPipeError, OSError, ValueError):
            pass
        finally:
            if pending:
                _record_line(direction, pending.decode("utf-8", errors="replace"))
            _close_stream_quietly(dst)

    sol_peak_rss = 0
    int_peak_rss = 0
    sol_timed_out = False
    int_timed_out = False
    idle_timed_out = False
    sol_memory_exceeded = False
    int_memory_exceeded = False
    int_finished_first = False
    sol_finished_at: Optional[float] = None
    int_finished_at: Optional[float] = None
    start_time = time.perf_counter()

    try:
        in_path = Path(test_case.in_path).resolve()
        if test_case.ans_path and Path(test_case.ans_path).exists():
            effective_ans = Path(test_case.ans_path).resolve()
        else:
            effective_ans = work_dir / "empty.ans"
            effective_ans.write_text("", encoding="utf-8")

        if norm_conv == "domjudge":
            feedback_dir.mkdir(parents=True, exist_ok=True)
            int_cmd = list(interactor_cmd) + [
                str(in_path),
                str(effective_ans),
                str(feedback_dir.resolve()),
            ]
        else:
            int_cmd = list(interactor_cmd) + [
                str(in_path),
                str(effective_ans),
            ]

        sol_env = _build_sandboxed_env(build_dir, include_pythonpath=True)
        int_env = _build_sandboxed_env(int_env_dir, include_pythonpath=True)

        sol_stderr_file = open(sol_stderr_path, "wb")
        int_stderr_file = open(int_stderr_path, "wb")

        popen_base: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "bufsize": 0,
        }
        if os.name == "nt":
            popen_base["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_base["start_new_session"] = True

        int_proc = subprocess.Popen(
            int_cmd,
            stderr=int_stderr_file,
            cwd=str(work_dir.resolve()),
            env=int_env,
            **popen_base,
        )
        sol_proc = subprocess.Popen(
            run_cmd,
            stderr=sol_stderr_file,
            cwd=str(build_dir.resolve()),
            env=sol_env,
            **popen_base,
        )

        try:
            sol_ps = psutil.Process(sol_proc.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            sol_ps = None
        try:
            int_ps = psutil.Process(int_proc.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            int_ps = None

        t_sol_to_int = threading.Thread(
            target=_relay,
            args=(sol_proc.stdout, int_proc.stdin, "S->I"),
            daemon=True,
        )
        t_int_to_sol = threading.Thread(
            target=_relay,
            args=(int_proc.stdout, sol_proc.stdin, "I->S"),
            daemon=True,
        )
        t_sol_to_int.start()
        t_int_to_sol.start()

        while True:
            now = time.perf_counter()
            sol_exit = sol_proc.poll()
            int_exit = int_proc.poll()

            if sol_exit is not None and sol_finished_at is None:
                sol_finished_at = now
            if int_exit is not None and int_finished_at is None:
                int_finished_at = now
                if sol_exit is None:
                    int_finished_first = True

            if sol_exit is not None and int_exit is not None:
                break

            with lock:
                out_exc = bool(state["output_exceeded"])
                last_act = float(state["last_activity"])

            if out_exc:
                kill_process_tree(sol_proc.pid)
                kill_process_tree(int_proc.pid)
                break

            if sol_exit is None:
                sol_rss = _sample_process_tree_rss(sol_ps)
                if sol_rss > sol_peak_rss:
                    sol_peak_rss = sol_rss
                if sol_peak_rss > memory_limit_mb * 1024 * 1024:
                    sol_memory_exceeded = True
                    kill_process_tree(sol_proc.pid)
                    kill_process_tree(int_proc.pid)
                    break

                if int_exit is not None and int_finished_at is not None and (now - int_finished_at) > 1.0:
                    # Interactor already finished; stop lingering solution waiting on closed stdin
                    kill_process_tree(sol_proc.pid)
                    break

                if (now - start_time) > sol_tl and int_exit is None:
                    sol_timed_out = True
                    kill_process_tree(sol_proc.pid)
                    kill_process_tree(int_proc.pid)
                    break

            if int_exit is None:
                int_rss = _sample_process_tree_rss(int_ps)
                if int_rss > int_peak_rss:
                    int_peak_rss = int_rss
                if int_peak_rss > interactor_memory_limit_mb * 1024 * 1024:
                    int_memory_exceeded = True
                    kill_process_tree(sol_proc.pid)
                    kill_process_tree(int_proc.pid)
                    break

                if sol_exit is not None and sol_finished_at is not None and (now - sol_finished_at) > 2.0:
                    int_timed_out = True
                    kill_process_tree(int_proc.pid)
                    break

                if (now - start_time) > int_tl:
                    int_timed_out = True
                    kill_process_tree(sol_proc.pid)
                    kill_process_tree(int_proc.pid)
                    break

            if sol_exit is None and int_exit is None and (now - last_act) > idle_limit:
                idle_timed_out = True
                kill_process_tree(sol_proc.pid)
                kill_process_tree(int_proc.pid)
                break

            time.sleep(0.01)

        sol_time_ms = round(((sol_finished_at or time.perf_counter()) - start_time) * 1000.0, 2)
        sol_mem_mb = round(sol_peak_rss / (1024 * 1024), 2)

        # Ensure both child trees are completely terminated before closing pipes / reading feedback
        if sol_proc.poll() is None:
            kill_process_tree(sol_proc.pid)
        if int_proc.poll() is None:
            kill_process_tree(int_proc.pid)

        for pipe_attr in (sol_proc.stdout, sol_proc.stdin, int_proc.stdout, int_proc.stdin):
            _close_stream_quietly(pipe_attr)

        if t_sol_to_int is not None:
            t_sol_to_int.join(timeout=0.5)
        if t_int_to_sol is not None:
            t_int_to_sol.join(timeout=0.5)

        _close_stream_quietly(sol_stderr_file)
        sol_stderr_file = None
        _close_stream_quietly(int_stderr_file)
        int_stderr_file = None

        sol_exit = sol_proc.returncode
        int_exit = int_proc.returncode

        with lock:
            out_exc = bool(state["output_exceeded"])
            transcript_lines = list(state["transcript_lines"])
            truncated = bool(state["transcript_truncated"])
            sol_preview_lines = list(state["sol_lines"])

        if truncated:
            transcript_lines.append("... [interaction transcript truncated]")
        transcript = "\n".join(transcript_lines)

        actual_preview = "\n".join(sol_preview_lines)
        if len(actual_preview) > max_preview_bytes:
            actual_preview = actual_preview[:max_preview_bytes] + "\n... [truncated]"

        max_stderr_bytes = max(max_preview_bytes, 8192)
        input_preview = read_file_preview(Path(test_case.in_path), max_preview_bytes)
        expected_preview = read_file_preview(Path(test_case.ans_path), max_preview_bytes) if test_case.ans_path else ""
        sol_stderr_preview = read_file_preview(sol_stderr_path, max_stderr_bytes)

        # Extract interactor diagnostic message
        int_msg = ""
        feedback_candidates: list[Path] = []
        if norm_conv == "domjudge":
            feedback_candidates.extend([
                feedback_dir / "judgemessage.txt",
                feedback_dir / "judgeerror.txt",
            ])
        feedback_candidates.append(int_stderr_path)
        cap = min(max_preview_bytes, 400)
        for cand in feedback_candidates:
            if cand.exists() and cand.is_file():
                preview = " ".join(read_file_preview(cand, cap).splitlines()).strip()
                if preview:
                    int_msg = preview
                    break

        int_explicit_wa = (
            (norm_conv == "domjudge" and int_exit == 43)
            or (norm_conv != "domjudge" and int_exit is not None and int_exit != 0)
        )
        int_explicit_ac = (
            (norm_conv == "domjudge" and int_exit == 42)
            or (norm_conv != "domjudge" and int_exit == 0)
        )
        benign_pipe_exit = sol_exit in (None, 0, -13, 141, 15, -15, 1)

        if out_exc:
            verdict = Verdict.RE.value
            diff_message = f"Interactive Output Limit Exceeded (> {MAX_CHILD_OUTPUT_BYTES // (1024 * 1024)} MB relayed)"
        elif sol_memory_exceeded:
            verdict = Verdict.MLE.value
            diff_message = f"Memory Limit Exceeded (> {memory_limit_mb} MB)"
        elif int_explicit_wa and not sol_timed_out and (int_finished_first or sol_exit in (None, 0)):
            # Interactor WA takes precedence even if closing the pipe caused BrokenPipeError / SIGPIPE in solution
            verdict = Verdict.WA.value
            if norm_conv == "domjudge":
                diff_message = f"Wrong Answer (DOMjudge Interactor): {int_msg}" if int_msg else "Wrong Answer (DOMjudge Interactor)"
            else:
                code_str = str(int_exit) if int_exit is not None else "unknown"
                diff_message = f"Wrong Answer (Interactor exit {code_str})" + (f": {int_msg}" if int_msg else "")
        elif idle_timed_out:
            verdict = Verdict.TLE.value
            diff_message = f"Time/Idleness Limit Exceeded (> {idle_limit:.1f}s without I/O — possible missing flush() or deadlock)"
        elif sol_timed_out:
            verdict = Verdict.TLE.value
            diff_message = f"Time Limit Exceeded (> {sol_tl}s)"
        elif int_memory_exceeded:
            verdict = Verdict.RE.value
            diff_message = f"Interactor Memory Limit Exceeded (> {interactor_memory_limit_mb} MB)"
        elif int_timed_out:
            verdict = Verdict.TLE.value
            diff_message = f"Interactor Time Limit Exceeded (> {int_tl:.1f}s)"
        elif int_explicit_ac and (sol_exit == 0 or (int_finished_first and benign_pipe_exit)):
            verdict = Verdict.AC.value
            label = "DOMjudge Interactor" if norm_conv == "domjudge" else "Interactor"
            diff_message = f"Accepted ({label}): {int_msg}" if int_msg else f"Accepted ({label})"
        elif sol_exit is not None and sol_exit != 0:
            verdict = Verdict.RE.value
            diff_message = f"Runtime Error (Exit Code {sol_exit})"
        elif norm_conv == "domjudge":
            code_str = str(int_exit) if int_exit is not None else "unknown"
            verdict = Verdict.WA.value
            diff_message = (
                f"Interactor Failed (DOMjudge exit {code_str}, expected 42/43)"
                + (f": {int_msg}" if int_msg else "")
            )
        else:
            code_str = str(int_exit) if int_exit is not None else "unknown"
            verdict = Verdict.WA.value
            diff_message = f"Wrong Answer (Interactor exit {code_str})" + (f": {int_msg}" if int_msg else "")

        return TestCaseResult(
            test_name=test_case.name,
            suite=test_case.suite,
            description=test_case.description,
            verdict=verdict,
            time_ms=sol_time_ms,
            memory_mb=sol_mem_mb,
            input_size_bytes=test_case.input_size_bytes,
            input_preview=input_preview,
            expected_preview=expected_preview,
            actual_preview=actual_preview,
            stderr_preview=sol_stderr_preview,
            diff_message=diff_message,
            interaction_transcript=transcript,
        )
    finally:
        if sol_proc is not None and sol_proc.poll() is None:
            kill_process_tree(sol_proc.pid)
        if int_proc is not None and int_proc.poll() is None:
            kill_process_tree(int_proc.pid)
        if sol_proc is not None:
            _close_stream_quietly(sol_proc.stdout)
            _close_stream_quietly(sol_proc.stdin)
        if int_proc is not None:
            _close_stream_quietly(int_proc.stdout)
            _close_stream_quietly(int_proc.stdin)
        _close_stream_quietly(sol_stderr_file)
        _close_stream_quietly(int_stderr_file)
        shutil.rmtree(work_dir, ignore_errors=True)


def run_generator_with_seed(
    gen_cmd: list[str],
    seed: int,
    build_dir: Path,
    *,
    time_limit_sec: float = 2.0,
    memory_limit_mb: int = 256,
    max_output_bytes: int = 256 * 1024,
) -> tuple[bool, str, str]:
    """
    Executes a compiled stress-test generator passing `str(seed)` as argv[1].
    Returns (success, generated_input_text, error_message).
    """
    build_dir.mkdir(parents=True, exist_ok=True)
    ensure_windows_python_shims(build_dir)
    run_id = uuid.uuid4().hex[:10]
    out_path = build_dir / f"gen_{run_id}.in"
    err_path = build_dir / f"gen_{run_id}.err"
    try:
        env = _build_sandboxed_env(build_dir, include_pythonpath=True)
        returncode, _, _, timed_out, memory_exceeded, output_exceeded = _execute_sandboxed_command(
            list(gen_cmd) + [str(seed)],
            cwd=build_dir,
            env=env,
            stdin_path=None,
            stdout_path=out_path,
            stderr_path=err_path,
            time_limit_sec=time_limit_sec,
            memory_limit_mb=memory_limit_mb,
            max_output_bytes=max_output_bytes,
        )
        if timed_out:
            return False, "", f"Generator Time Limit Exceeded (> {time_limit_sec}s) on seed {seed}."
        if memory_exceeded:
            return False, "", f"Generator Memory Limit Exceeded (> {memory_limit_mb} MB) on seed {seed}."
        if output_exceeded:
            return False, "", f"Generator Output Limit Exceeded (> {max_output_bytes // 1024} KB) on seed {seed}."
        if returncode is None or returncode != 0:
            err_snip = read_file_preview(err_path, 500).strip()
            return False, "", f"Generator exited with code {returncode} on seed {seed}" + (f": {err_snip}" if err_snip else "")
        text = out_path.read_text(encoding="utf-8", errors="replace") if out_path.exists() else ""
        return True, text, ""
    finally:
        for p in (out_path, err_path):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass


def run_command_to_file(
    run_cmd: list[str],
    stdin_path: Path,
    stdout_path: Path,
    build_dir: Path,
    *,
    time_limit_sec: float = 2.0,
    memory_limit_mb: int = 1024,
) -> tuple[str, str]:
    """
    Runs a command reading from stdin_path and writing full stdout to stdout_path on disk
    (no 500-byte truncation). Returns (verdict_str, error_summary).
    """
    build_dir.mkdir(parents=True, exist_ok=True)
    ensure_windows_python_shims(build_dir)
    err_path = build_dir / f"cmd_{uuid.uuid4().hex[:10]}.err"
    try:
        env = _build_sandboxed_env(build_dir, include_pythonpath=True)
        returncode, _, _, timed_out, memory_exceeded, output_exceeded = _execute_sandboxed_command(
            run_cmd,
            cwd=build_dir,
            env=env,
            stdin_path=stdin_path,
            stdout_path=stdout_path,
            stderr_path=err_path,
            time_limit_sec=time_limit_sec,
            memory_limit_mb=memory_limit_mb,
        )
        if timed_out:
            return Verdict.TLE.value, f"Time Limit Exceeded (> {time_limit_sec}s)"
        if memory_exceeded:
            return Verdict.MLE.value, f"Memory Limit Exceeded (> {memory_limit_mb} MB)"
        if output_exceeded:
            return Verdict.RE.value, "Output Limit Exceeded"
        if returncode is None or returncode != 0:
            err_snip = read_file_preview(err_path, 400).strip()
            return Verdict.RE.value, f"Runtime Error (Exit Code {returncode})" + (f": {err_snip}" if err_snip else "")
        return Verdict.AC.value, ""
    finally:
        try:
            if err_path.exists():
                err_path.unlink()
        except OSError:
            pass
