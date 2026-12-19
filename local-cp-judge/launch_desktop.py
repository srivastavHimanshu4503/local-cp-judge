"""Cross-platform Desktop App & Local Server Wrapper for Local CP Judge."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Optional

APP_DIR = Path(__file__).resolve().parent
REPO_ROOT = APP_DIR.parent


def _is_port_free(host: str, port: int) -> bool:
    """Checks whether host:port can be bound exclusively without conflicting listeners."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def select_listen_port(preferred_port: int = 8080, *, host: str = "127.0.0.1", strict: bool = False) -> int:
    """
    Returns preferred_port if available (preserving same-origin localStorage/cookies),
    otherwise binds an ephemeral free port unless strict=True.
    """
    if preferred_port > 0 and _is_port_free(host, preferred_port):
        return preferred_port
    if strict and preferred_port > 0:
        raise RuntimeError(f"Requested port {preferred_port} on {host} is already in use.")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def wait_for_server(base_url: str, *, proc: Optional[subprocess.Popen] = None, timeout_sec: float = 30.0) -> bool:
    """Polls /api/system/status until the FastAPI backend is ready or proc exits."""
    deadline = time.monotonic() + timeout_sec
    status_url = f"{base_url.rstrip('/')}/api/system/status"
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            return False
        try:
            req = urllib.request.Request(status_url, method="GET")
            with urllib.request.urlopen(req, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(0.15)
    return False


def find_app_browser_executable() -> Optional[Path]:
    """Finds Chromium/Edge/Chrome/Brave binary supporting standalone --app desktop mode."""
    candidates: list[Path] = []
    if os.name == "nt":
        for name in ("msedge.exe", "chrome.exe", "brave.exe"):
            hit = shutil.which(name)
            if hit:
                candidates.append(Path(hit))
        for env_key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            root = os.environ.get(env_key)
            if not root:
                continue
            rpath = Path(root)
            candidates.extend([
                rpath / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                rpath / "Google" / "Chrome" / "Application" / "chrome.exe",
                rpath / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
                rpath / "Chromium" / "Application" / "chrome.exe",
            ])
    elif sys.platform == "darwin":
        app_bins = [
            "Google Chrome.app/Contents/MacOS/Google Chrome",
            "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "Brave Browser.app/Contents/MacOS/Brave Browser",
            "Chromium.app/Contents/MacOS/Chromium",
        ]
        for rel in app_bins:
            candidates.append(Path("/Applications") / rel)
            candidates.append(Path.home() / "Applications" / rel)
        for name in ("google-chrome", "chromium", "microsoft-edge"):
            hit = shutil.which(name)
            if hit:
                candidates.append(Path(hit))
    else:
        for name in (
            "google-chrome",
            "google-chrome-stable",
            "chromium",
            "chromium-browser",
            "microsoft-edge",
            "microsoft-edge-stable",
            "brave-browser",
        ):
            hit = shutil.which(name)
            if hit:
                candidates.append(Path(hit))
        candidates.extend([
            Path("/usr/bin/google-chrome"),
            Path("/usr/bin/chromium"),
            Path("/usr/bin/chromium-browser"),
            Path("/snap/bin/chromium"),
        ])

    for cand in candidates:
        try:
            if cand.exists() and cand.is_file():
                return cand
        except OSError:
            continue
    return None


def _terminate_process(proc: Optional[subprocess.Popen]) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=4)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def install_desktop_shortcut() -> Path:
    """Creates a clean desktop/application menu shortcut for launching Local CP Judge."""
    if os.name == "nt":
        onedrive_desk = Path(os.environ["OneDrive"]) / "Desktop" if os.environ.get("OneDrive") else None
        desktop_dir = onedrive_desk if (onedrive_desk and onedrive_desk.is_dir()) else (Path.home() / "Desktop")
        desktop_dir.mkdir(parents=True, exist_ok=True)
        shortcut_path = desktop_dir / "Local CP Judge.cmd"
        launcher = (REPO_ROOT / "run.bat") if (REPO_ROOT / "run.bat").exists() else (APP_DIR / "run.bat")
        shortcut_path.write_text(
            f'@echo off\r\ncall "{launcher.resolve()}" %*\r\n',
            encoding="utf-8",
        )
        return shortcut_path

    launcher_sh = (REPO_ROOT / "run.sh") if (REPO_ROOT / "run.sh").exists() else (APP_DIR / "run.sh")
    if sys.platform == "darwin":
        desktop_dir = Path.home() / "Desktop"
        desktop_dir.mkdir(parents=True, exist_ok=True)
        cmd_path = desktop_dir / "Local CP Judge.command"
        cmd_path.write_text(
            f'#!/usr/bin/env bash\nexec "{launcher_sh.resolve()}" "$@"\n',
            encoding="utf-8",
        )
        os.chmod(cmd_path, 0o755)
        return cmd_path

    apps_dir = Path.home() / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    desktop_file = apps_dir / "local-cp-judge.desktop"
    desktop_file.write_text(
        "\n".join([
            "[Desktop Entry]",
            "Type=Application",
            "Name=Local CP Judge",
            "Comment=Standalone Competitive Programming Judge & DSA Workspace",
            f'Exec="{launcher_sh.resolve()}"',
            f'Path={APP_DIR.resolve()}',
            "Terminal=false",
            "Categories=Development;IDE;Education;",
        ]) + "\n",
        encoding="utf-8",
    )
    os.chmod(desktop_file, 0o755)
    return desktop_file


def _run_pywebview(url: str, title: str) -> bool:
    try:
        import webview  # type: ignore
    except ImportError:
        return False

    webview.create_window(title, url, width=1380, height=860, min_size=(960, 640))
    webview.start()
    return True


def _run_chromium_app_window(browser_exe: Path, url: str) -> subprocess.Popen:
    profile_dir = APP_DIR / ".local_auth" / "desktop_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(browser_exe),
        f"--app={url}",
        f"--user-data-dir={profile_dir.resolve()}",
        "--window-size=1380,860",
        "--new-window",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    return subprocess.Popen(cmd, cwd=str(APP_DIR))


def launch(
    *,
    mode: str = "auto",
    port: int = 8080,
    strict_port: bool = False,
    title: str = "Local CP Judge",
) -> int:
    host = "127.0.0.1"
    chosen_port = select_listen_port(port, host=host, strict=strict_port)
    base_url = f"http://{host}:{chosen_port}"

    server_cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        host,
        "--port",
        str(chosen_port),
        "--log-level",
        "warning",
    ]
    server_proc = subprocess.Popen(server_cmd, cwd=str(APP_DIR))

    def _handle_sig(_signum, _frame):
        _terminate_process(server_proc)
        raise SystemExit(0)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle_sig)
        except Exception:
            pass

    try:
        if not wait_for_server(base_url, proc=server_proc, timeout_sec=35.0):
            print("[ERROR] Local CP Judge server failed to start cleanly.", file=sys.stderr)
            return 1

        norm_mode = (mode or "auto").strip().lower()
        print(f"READY {base_url} (mode={norm_mode})", flush=True)

        if norm_mode == "headless":
            server_proc.wait()
            return server_proc.returncode or 0

        if norm_mode in ("auto", "app"):
            if _run_pywebview(base_url, title):
                return 0

            browser_exe = find_app_browser_executable()
            if browser_exe is not None:
                started_at = time.monotonic()
                app_proc = _run_chromium_app_window(browser_exe, base_url)
                rc = app_proc.wait()
                # If Chromium delegated the window to a background pre-boosted browser process
                # and exited immediately (<2s), keep the local server alive until Ctrl+C.
                if (time.monotonic() - started_at) < 2.0 and rc == 0 and server_proc.poll() is None:
                    print("[INFO] Desktop window attached to active browser service. Press Ctrl+C to stop server.", flush=True)
                    server_proc.wait()
                return 0

        # Clean default browser fallback (--browser or no standalone Chromium/Edge detected)
        webbrowser.open(base_url)
        server_proc.wait()
        return server_proc.returncode or 0
    except KeyboardInterrupt:
        return 0
    finally:
        _terminate_process(server_proc)


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Launch Local CP Judge desktop window and local ASGI server.")
    parser.add_argument("--mode", choices=("auto", "app", "browser", "headless"), default="auto")
    parser.add_argument("--app", action="store_true", help="Alias for --mode app.")
    parser.add_argument("--browser", action="store_true", help="Open in system default browser instead of app window.")
    parser.add_argument("--headless", "--no-open", action="store_true", help="Start server without opening any browser.")
    parser.add_argument("--port", type=int, default=8080, help="Preferred localhost port (default: 8080).")
    parser.add_argument("--strict-port", action="store_true", help="Fail instead of selecting an alternate free port if busy.")
    parser.add_argument("--install-shortcut", action="store_true", help="Install OS launcher shortcut and exit.")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    if args.install_shortcut:
        created = install_desktop_shortcut()
        print(json.dumps({"success": True, "shortcut": str(created)}))
        return 0

    mode = args.mode
    if args.headless:
        mode = "headless"
    elif args.browser:
        mode = "browser"
    elif args.app:
        mode = "app"

    return launch(mode=mode, port=args.port, strict_port=args.strict_port)


if __name__ == "__main__":
    raise SystemExit(main())
