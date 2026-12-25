@echo off
setlocal
cd /d "%~dp0\.."

echo === [rag-guard-pg] Start FastAPI HTTP/SSE Adapter (http://127.0.0.1:8000) ===
if not exist ".venv\Scripts\rag-guard-api.exe" (
    echo [ERROR] .venv not set up. Run .bit_scripts\01_setup.bat first.
    pause
    exit /b 1
)

echo Swagger docs: http://127.0.0.1:8000/docs
".venv\Scripts\rag-guard-api.exe"
pause
