@echo off
setlocal
cd /d "%~dp0\.."

set "PORT=%~1"
if "%PORT%"=="" set "PORT=8001"

echo === [rag-guard-pg] Start MCP Server (Streamable HTTP on 127.0.0.1:%PORT%) ===
if not exist ".venv\Scripts\rag-guard-mcp.exe" (
    echo [ERROR] .venv not set up. Run .bit_scripts\01_setup.bat first.
    pause
    exit /b 1
)

".venv\Scripts\rag-guard-mcp.exe" --transport http --host 127.0.0.1 --port %PORT%
pause
