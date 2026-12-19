#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "====================================================================="
echo "               Local CP Judge -- Cross-Platform Launcher             "
echo "====================================================================="
echo "Working Directory: $(pwd)"

PYTHON_BIN=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
      PYTHON_BIN="$cand"
      break
    fi
  fi
done

if [ -z "$PYTHON_BIN" ]; then
  echo "[ERROR] Python 3.10+ was not found on your PATH." >&2
  echo "Please install Python 3.10+ (e.g. brew install python, or sudo apt install python3 python3-venv python3-pip)." >&2
  exit 1
fi

VENV_DIR="${SCRIPT_DIR}/.venv"
VENV_PY="${VENV_DIR}/bin/python"

if [ ! -x "$VENV_PY" ]; then
  echo "[INFO] Virtual environment not detected. Creating .venv..."
  if ! "$PYTHON_BIN" -m venv "$VENV_DIR"; then
    echo "[ERROR] Failed to create virtual environment (.venv)." >&2
    echo "On Debian/Ubuntu systems, ensure python3-venv is installed: sudo apt install python3-venv" >&2
    exit 1
  fi
fi

if ! "$VENV_PY" -c "import fastapi, uvicorn, psutil, yaml, multipart, pydantic" >/dev/null 2>&1; then
  echo "[INFO] Installing dependencies from requirements.lock / requirements.txt..."
  "$VENV_PY" -m pip install --upgrade pip
  if [ -f "${SCRIPT_DIR}/requirements.lock" ]; then
    "$VENV_PY" -m pip install -r "${SCRIPT_DIR}/requirements.lock"
  else
    "$VENV_PY" -m pip install -r "${SCRIPT_DIR}/requirements.txt"
  fi
  echo "[INFO] Environment setup completed successfully."
fi

if [ -f "${SCRIPT_DIR}/../bootstrap_contests.py" ]; then
  echo "[INFO] Verifying and preparing contest archives..."
  "$VENV_PY" "${SCRIPT_DIR}/../bootstrap_contests.py" || \
    echo "[WARN] Contest bootstrap reported an issue. Continuing startup..."
fi

echo "[INFO] Starting Local CP Judge desktop/server launcher..."
exec "$VENV_PY" "${SCRIPT_DIR}/launch_desktop.py" "$@"
