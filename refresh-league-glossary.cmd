@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Please run setup.cmd first.
  pause
  exit /b 1
)
echo Refreshing Korean League champion, item, and vocabulary data...
".venv\Scripts\python.exe" "companion\seed_league_glossary.py"
if errorlevel 1 (
  echo Refresh failed. Check your internet connection and try again.
) else (
  echo Done. Restart the subtitle companion to load the refreshed glossary.
)
pause
