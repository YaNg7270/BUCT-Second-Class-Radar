@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title BUCT Second Class Radar

set "PYTHON_EXE="
set "PYTHON_ARGS="

py -3.12 -c "import sys" >nul 2>&1
if not errorlevel 1 (
    set "PYTHON_EXE=py"
    set "PYTHON_ARGS=-3.12"
)

if not defined PYTHON_EXE (
    python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
    if not errorlevel 1 set "PYTHON_EXE=python"
)

if not defined PYTHON_EXE (
    echo [ERROR] Python 3.12 or newer was not found.
    echo Install Python 3.12 and enable Add Python to PATH.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating the local Python environment...
    %PYTHON_EXE% %PYTHON_ARGS% -m venv .venv
    if errorlevel 1 goto :failed
)

".venv\Scripts\python.exe" -c "import requests, feedparser, bs4" >nul 2>&1
if errorlevel 1 (
    echo Installing required packages...
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
    if errorlevel 1 goto :failed
)

echo Starting the radar. Close this window to stop it.
".venv\Scripts\python.exe" app.py --open-browser
if errorlevel 1 (
    echo.
    echo [ERROR] Startup failed. Review the message above.
    pause
    exit /b 1
)
exit /b 0

:failed
echo.
echo [ERROR] Environment setup failed. Check Python and network access.
pause
exit /b 1
