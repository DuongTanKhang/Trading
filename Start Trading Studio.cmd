@echo off
setlocal
set "ROOT=%~dp0"
if not exist "%ROOT%.venv\Scripts\pythonw.exe" (
  echo Python virtual environment missing. See README.md setup.
  pause
  exit /b 1
)
start "" "%ROOT%.venv\Scripts\pythonw.exe" "%ROOT%scripts\trading_launcher.py"
