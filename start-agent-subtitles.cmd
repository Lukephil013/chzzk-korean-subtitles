@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Run setup.cmd first.
  pause
  exit /b 1
)

echo Starting adaptive League-aware Korean subtitles...
echo Loading your OpenAI API key from the local .env file.
echo If it is not saved yet, run set-api-key.cmd once.
echo New caption text may be sent to OpenAI for correction.
echo Learned terms and repeated corrections are stored locally.
echo Transcript dashboard: http://127.0.0.1:8766
echo.
".venv\Scripts\python.exe" "companion\server.py" --model small --device cpu --agent adaptive --require-api-key
echo.
echo Subtitle session ended. Opening today's vocabulary review...
start "Korean Vocabulary Review" ".venv\Scripts\pythonw.exe" "companion\vocabulary_review.py"
