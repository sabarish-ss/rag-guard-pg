@echo off
setlocal
cd /d "%~dp0\.."

echo === [rag-guard-pg] Run Category-Level Evals (40 Golden Cases) ===
if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] .venv not set up. Run .bit_scripts\01_setup.bat first.
    pause
    exit /b 1
)

if /i "%~1"=="--live" (
    ".venv\Scripts\python.exe" evals\run_evals.py --tag live
) else if /i "%~1"=="--gate" (
    ".venv\Scripts\python.exe" evals\run_evals.py --offline --tag candidate --baseline evals\latest_report.json
) else (
    ".venv\Scripts\python.exe" evals\run_evals.py --offline --tag baseline
)

set "RC=%ERRORLEVEL%"
pause
exit /b %RC%
