@echo off
setlocal enabledelayedexpansion

:: Switch to the directory containing this batch file (local-cp-judge\)
cd /d "%~dp0"

echo =====================================================================
echo                      Local CP Judge -- Launcher
echo =====================================================================
echo Working Directory: %CD%

:: Check for Python in PATH
where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python was not found in your system PATH.
    echo Please install Python 3.10+ from https://www.python.org/ and check "Add python.exe to PATH".
    pause
    exit /b 1
)

:: Ensure virtual environment & dependencies exist cleanly
if not exist ".venv\Scripts\python.exe" (
    echo [INFO] Virtual environment not detected. Creating .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment (.venv^).
        pause
        exit /b 1
    )
)

.venv\Scripts\python.exe -c "import fastapi, uvicorn, psutil, yaml, multipart, pydantic" >nul 2>nul
if errorlevel 1 (
    echo [INFO] Installing dependencies from requirements.lock / requirements.txt...
    .venv\Scripts\python.exe -m pip install --upgrade pip
    if exist "requirements.lock" (
        .venv\Scripts\python.exe -m pip install -r requirements.lock
    ) else (
        .venv\Scripts\python.exe -m pip install -r requirements.txt
    )
    if errorlevel 1 (
        echo [ERROR] Failed to install dependencies.
        pause
        exit /b 1
    )
    echo [INFO] Environment setup completed successfully.
)

:: Extract & initialize all contest archives (samples, hidden tests, statements, starter templates)
if exist "..\bootstrap_contests.py" (
    echo [INFO] Verifying and preparing contest archives...
    .venv\Scripts\python.exe ..\bootstrap_contests.py
    if errorlevel 1 (
        echo [WARN] Contest bootstrap reported an issue. Continuing startup...
    )
)

:: Start standalone desktop wrapper (Edge/Chrome app window or default browser fallback)
echo [INFO] Starting Local CP Judge...
.venv\Scripts\python.exe launch_desktop.py %*
if errorlevel 1 (
    echo.
    echo [INFO] Server stopped or exited with an error.
    pause
)
