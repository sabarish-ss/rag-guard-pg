@echo off
setlocal
cd /d "%~dp0\.."

:menu
cls
echo ============================================
echo   rag-guard-pg — Quick Control Menu
echo ============================================
echo   1. Setup (uv venv + deps + .env)
echo   2. Start Postgres + pgvector (Docker)
echo   3. Start MCP Server (stdio)
echo   4. Start MCP Server (HTTP :8001)
echo   5. Start FastAPI SSE Adapter (:8000)
echo   6. Start Adminer Web UI (:8080)
echo   7. DB Status (counts + DLQ + evals)
echo   8. Run Offline Unit Tests (pytest)
echo   9. Run Offline Golden Evals (40 cases)
echo   L. Lint Check (ruff)
echo   K. Kill Ports (8000 / 8001 / 8080)
echo   S. Stop DB (keep data)
echo   A. Stop ALL (ports + Adminer + DB)
echo   R. Reset DB (WIPE volume)
echo   0. Exit
echo ============================================
set /p "CHOICE=Select option: "

if "%CHOICE%"=="1" ( call "%~dp001_setup.bat" & goto :menu )
if "%CHOICE%"=="2" ( call "%~dp002_start_db.bat" & goto :menu )
if "%CHOICE%"=="3" ( call "%~dp003_start_mcp_stdio.bat" & goto :menu )
if "%CHOICE%"=="4" ( call "%~dp004_start_mcp_http.bat" & goto :menu )
if "%CHOICE%"=="5" ( call "%~dp005_start_api.bat" & goto :menu )
if "%CHOICE%"=="6" ( call "%~dp006_start_adminer.bat" & goto :menu )
if "%CHOICE%"=="7" ( call "%~dp014_db_status.bat" & goto :menu )
if "%CHOICE%"=="8" ( call "%~dp011_run_tests.bat" & goto :menu )
if "%CHOICE%"=="9" ( call "%~dp012_run_evals.bat" & goto :menu )
if /i "%CHOICE%"=="L" ( call "%~dp013_lint.bat" & goto :menu )
if /i "%CHOICE%"=="K" ( call "%~dp009_kill_ports.bat" & goto :menu )
if /i "%CHOICE%"=="S" ( call "%~dp007_stop_db.bat" & goto :menu )
if /i "%CHOICE%"=="A" ( call "%~dp010_stop_all.bat" & goto :menu )
if /i "%CHOICE%"=="R" ( call "%~dp008_reset_db.bat" & goto :menu )
if "%CHOICE%"=="0" exit /b 0
goto :menu
