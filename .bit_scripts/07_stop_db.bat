@echo off
setlocal
cd /d "%~dp0\.."

echo === [rag-guard-pg] Stop Postgres (keeps data volume) ===
docker stop rag-guard-adminer >nul 2>&1
docker compose down
echo [OK] Containers stopped. Data volume preserved.
pause
