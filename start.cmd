@echo off
cd /d "%~dp0"
if not exist apps\desktop\node_modules\@ice\core (
 call pnpm install --frozen-lockfile || exit /b 1
)
if not exist .venv\Scripts\python.exe (
 call pnpm run setup || exit /b 1
)
call pnpm start
if errorlevel 1 pause
