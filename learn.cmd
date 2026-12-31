@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run pnpm run setup first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -B -X utf8 "scripts\learning_center.py" %*
if errorlevel 1 pause
