@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>nul || (echo Python 3.12 is required. & pause & exit /b 1)
python server.py --open
if errorlevel 1 pause
