@echo off
setlocal
cd /d "%~dp0\.."

echo === [rag-guard-pg] Start Adminer Web UI (http://localhost:8080) ===

docker ps -a --format "{{.Names}}" | findstr /x "rag-guard-adminer" >nul 2>&1
if errorlevel 1 (
    docker run -d --name rag-guard-adminer --network rag-guard-pg_default -p 8080:8080 adminer
) else (
    docker start rag-guard-adminer
)

if errorlevel 1 (
    echo [ERROR] Failed to start Adminer. Ensure Postgres stack is up via 02_start_db.bat.
    pause
    exit /b 1
)

echo.
echo Open: http://localhost:8080
echo   System:   PostgreSQL
echo   Server:   rag-guard-pg-db
echo   Username: ragguard
echo   Password: ragguard
echo   Database: ragguard
pause
