@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Run setup.cmd first.
  pause
  exit /b 1
)

echo Starting local Korean subtitles...
echo Local mode: no API key or OpenAI account is needed.
echo Keep this window open while watching CHZZK.
echo The first start downloads the Whisper small model and can take a few minutes.
echo Transcript dashboard: http://127.0.0.1:8766
echo.
".venv\Scripts\python.exe" "companion\server.py" --model small --device cpu
echo.
echo Subtitle session ended. Opening today's vocabulary review...
start "Korean Vocabulary Review" ".venv\Scripts\pythonw.exe" "companion\vocabulary_review.py"
