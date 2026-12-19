# Local CP Judge & LeetCode-Style Practice Workspace

A standalone local competitive programming web judge and workspace manager for DOMjudge / ICPC contest archives and local CP practice folders (`Python 3`, `C++ 20`, `Java`), styled after a LeetCode dark coding practice session.

## Repository Structure

```text
.
├── run.bat                        # 1-click Windows launcher (setup + extract contests + Desktop wrapper)
├── run.sh                         # 1-click Linux/macOS launcher (setup + extract contests + Desktop wrapper)
├── bootstrap_contests.py          # Extracts contests/*.zip + applies statements & starter templates
├── populate_15oct_statements.py   # Formatted HTML/Markdown statements for 15oct-contest
├── contests/                      # Included contest archives (.zip) with sample & secret test cases
└── local-cp-judge/                # FastAPI backend, offline Monaco/KaTeX/Lucide UI, templates & workspaces
    ├── app/                       # FastAPI server, runner, comparator, DOMjudge parser, CP practice registry
    ├── static/                    # Offline frontend HTML / CSS / JS & bundled vendor assets (static/vendor/)
    ├── scripts/                   # Vendor asset verifier & portable bundle packager (build_release.py)
    ├── templates/                 # Global starter templates (Python / C++ / Java)
    ├── contest_templates/         # Problem-specific starter templates for extracted contests
    ├── workspaces/                # Tracked starter contests (10sep, 17sep) + extracted contest dirs
    ├── launch_desktop.py          # Cross-platform Desktop App Window & local server wrapper
    ├── run.bat                    # Core Windows launcher
    └── run.sh                     # Core Linux/macOS launcher
```

## Quick Start (Windows, macOS & Linux)

1. Clone this repository:
   ```bash
   git clone https://github.com/srivastavHimanshu4503/local-cp-judge.git
   cd local-cp-judge
   ```
2. Launch:
   * **Windows**: Double-click **`run.bat`** (or run `run.bat` from terminal).
   * **macOS / Linux**:
     ```bash
     chmod +x run.sh local-cp-judge/run.sh
     ./run.sh
     ```
   It automatically:
   - Creates `local-cp-judge/.venv` and installs locked dependencies (`requirements.lock`).
   - Extracts all contest `.zip` archives in `contests/` into `local-cp-judge/workspaces/` with **sample + hidden (secret) test cases**, **formatted problem statements**, **starter templates**, and the **Mock Quiz**.
   - Opens **Local CP Judge** cleanly inside a standalone **Desktop App Window** (`--app` via OS Edge/Chrome/Chromium or optional `pywebview`), or automatically falls back to your default browser (`127.0.0.1:8080`, or next free localhost port if `8080` is busy).

### Launcher Flags & Desktop Shortcut
Pass optional flags to either `run.bat` or `./run.sh`:
* `--browser` — Open in your default browser tab instead of standalone app window mode.
* `--headless` — Start the local ASGI server without opening a window/browser.
* `--port 9000` — Prefer a custom localhost port (auto-selects a free port unless `--strict-port` is also passed).
* `--install-shortcut` — Install a desktop/application launcher shortcut on Windows, macOS, or Linux.

### Portable Offline Release Bundle
From `local-cp-judge/`:
```bash
python scripts/build_release.py --format zip
```
Outputs a clean self-contained archive under `dist/` containing source, offline vendored assets (`static/vendor/`), templates, `contests/*.zip`, and `run.bat` / `run.sh` (without `.venv/`, local databases, or personal workspace data).

## Features
* **100% Offline Ready:** All fonts (`Inter`, `JetBrains Mono`), `KaTeX`, `Lucide` icons, and `Monaco Editor` languages (`Python`, `C++`, `Java`) are pre-bundled under `static/vendor/` with Subresource Integrity (SRI) hashes.
* **LeetCode Dark Workspace & Multiple Themes:** Resizable split cards for Description/Submissions/Solutions, Monaco Code Editor (`Python 3`, `C++ 20`, `Java`), Virtual Contest Timer, Theme Gallery, and Contest Checklist.
* **Sample, Hidden, Float & Custom Checker Judging:** Streaming judge with `Exact`, `Ignore Spaces` (tokens), `Float 1e-6`/`1e-9` tolerance, and isolated per-user **Custom Special Judges** (`Standard` exit `0=AC` and `DOMjudge` exit `42=AC/43=WA` conventions). Archive `output_validators/` scripts are previewed read-only and never auto-executed.
* **SM-2 Spaced-Repetition Review Queue:** Auto-enrolls Accepted problems and schedules review intervals (`Again` / `Hard` / `Good` / `Easy`) with recall notes persisted per user.
* **Local CP Practice Folders (`LOCALCP_PRACTICE_DIRS` or UI Linker):** Read-only copy-on-edit support for Codeforces / CSES folders with `.cph` test cases, CSES statement scraping, Codeforces Bookmarklet/Paste importer, and CF handle verdict sync.

## Verification
From `local-cp-judge/`:
```bash
python test_security_owasp.py
python test_api.py
```
