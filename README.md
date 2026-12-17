# Local CP Judge & LeetCode-Style Practice Workspace

A standalone local competitive programming web judge and workspace manager for DOMjudge / ICPC contest archives and local CP practice folders (`Python 3`, `C++ 20`, `Java`), styled after a LeetCode dark coding practice session.

## Repository Structure

```text
.
├── run.bat                        # 1-click Windows launcher (setup + extract contests + start server)
├── bootstrap_contests.py          # Extracts contests/*.zip + applies statements & starter templates
├── populate_15oct_statements.py   # Formatted HTML/Markdown statements for 15oct-contest
├── contests/                      # Included contest archives (.zip) with sample & secret test cases
└── local-cp-judge/                # FastAPI backend, Monaco + LeetCode Dark frontend, templates & workspaces
    ├── app/                       # FastAPI server, runner, comparator, DOMjudge parser, CP practice registry
    ├── static/                    # Frontend HTML / CSS / JS
    ├── templates/                 # Global starter templates (Python / C++ / Java)
    ├── contest_templates/         # Problem-specific starter templates for extracted contests
    ├── workspaces/                # Tracked starter contests (10sep, 17sep) + extracted contest dirs
    └── run.bat                    # Core Windows launcher
```

## Quick Start (Windows)

1. Clone this repository:
   ```bash
   git clone https://github.com/srivastavHimanshu4503/local-cp-judge.git
   cd local-cp-judge
   ```
2. Double-click **`run.bat`** (or run `run.bat` from terminal).
   It automatically:
   - Creates `local-cp-judge/.venv` and installs dependencies (`requirements.txt`).
   - Extracts all 7 `.zip` contest archives in `contests/` into `local-cp-judge/workspaces/` with **sample + hidden (secret) test cases**, **formatted problem statements**, **starter templates**, and the **Mock Quiz**.
   - Opens [http://127.0.0.1:8080](http://127.0.0.1:8080) in your browser.

## Features
* **LeetCode Dark Floating Card Workspace:** Resizable split cards for Description/Submissions/Solutions, Monaco Code Editor (`Python 3`, `C++ 20`, `Java`), and Test Result / Testcase / Custom Input / Stress Tester.
* **Sample & Secret Judging:** Edit sample testcases per session; **Run** (`Ctrl + '`) tests samples while **Submit** (`Ctrl + Enter`) runs all sample + hidden test cases with streaming verdicts, diffs, and memory/runtime tracking.
* **Local CP Practice Folders (`E:\CP Practice`):** Read-only copy-on-edit support for Codeforces / CSES folders with `.cph` test cases, open CSES statement scraping, 1-click Codeforces Bookmarklet/Paste importer, and CF handle verdict sync.

## Verification
From `local-cp-judge/`:
```bash
.venv\Scripts\python.exe test_api.py
```
