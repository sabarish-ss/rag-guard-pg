@echo off
setlocal
cd /d "%~dp0\.."

echo === [rag-guard-pg] Stop EVERYTHING (ports + Adminer + Postgres) ===
call "%~dp009_kill_ports.bat" "8000 8001 8080" <nul
docker stop rag-guard-adminer >nul 2>&1
docker compose down
echo.
echo [OK] All rag-guard-pg services stopped. Data volume preserved.
pause
