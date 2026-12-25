@echo off
setlocal
cd /d "%~dp0\.."

echo === [rag-guard-pg] Start MCP Server (stdio) ===
if not exist ".venv\Scripts\rag-guard-mcp.exe" (
    echo [ERROR] .venv not set up. Run .bit_scripts\01_setup.bat first.
    pause
    exit /b 1
)

".venv\Scripts\rag-guard-mcp.exe" --transport stdio
