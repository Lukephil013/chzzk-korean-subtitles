@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Please run setup.cmd first.
  pause
  exit /b 1
)
start "CHZZK Subtitle Control Center" ".venv\Scripts\pythonw.exe" "companion\control_center.py"
