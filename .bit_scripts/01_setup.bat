@echo off
setlocal
cd /d "%~dp0\.."

echo === [rag-guard-pg] Setup (uv venv + deps + .env) ===

where uv >nul 2>&1
if errorlevel 1 (
    echo [ERROR] uv is not installed or not in PATH.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating .venv with uv...
    uv venv
    if errorlevel 1 goto :fail
) else (
    echo .venv already exists. Skipping creation.
)

echo Installing rag-guard-pg[dev]...
uv pip install -e ".[dev]"
if errorlevel 1 goto :fail

if not exist ".env" (
    echo Copying .env.example to .env...
    copy ".env.example" ".env" >nul
) else (
    echo .env already exists. Keeping existing file.
)

echo.
echo [OK] Setup complete. Next: run .bit_scripts\02_start_db.bat
pause
exit /b 0

:fail
echo [ERROR] Setup failed. Check output above.
pause
exit /b 1
