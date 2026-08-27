@echo off
setlocal
cd /d "%~dp0"

echo Setting up the local Korean subtitle companion...
py -3.11 -m venv .venv
if errorlevel 1 goto :failed

".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto :failed

".venv\Scripts\python.exe" -m pip install -r "companion\requirements.txt"
if errorlevel 1 goto :failed

echo.
echo Setup finished. You can now double-click launch-control-center.cmd.
pause
exit /b 0

:failed
echo.
echo Setup did not finish. Check the message above.
pause
exit /b 1
