@echo off
setlocal
cd /d "%~dp0\.."

echo === [rag-guard-pg] Run Offline Unit Tests (pytest) ===
if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] .venv not set up. Run .bit_scripts\01_setup.bat first.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pytest -v
set "RC=%ERRORLEVEL%"
pause
exit /b %RC%
