@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Run setup.cmd first.
  pause
  exit /b 1
)

".venv\Scripts\python.exe" "companion\configure_api_key.py"
pause
