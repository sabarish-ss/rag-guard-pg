@echo off
setlocal
cd /d "%~dp0\.."

echo === [rag-guard-pg] Lint Check (ruff) ===
if not exist ".venv\Scripts\ruff.exe" (
    echo [ERROR] .venv not set up. Run .bit_scripts\01_setup.bat first.
    pause
    exit /b 1
)

if /i "%~1"=="--fix" (
    ".venv\Scripts\ruff.exe" check --fix src tests evals
) else (
    ".venv\Scripts\ruff.exe" check src tests evals
)

set "RC=%ERRORLEVEL%"
pause
exit /b %RC%
