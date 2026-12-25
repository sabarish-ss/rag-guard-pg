@echo off
setlocal
cd /d "%~dp0\.."

echo === [rag-guard-pg] RESET DATABASE (WIPES ALL CHUNKS, DLQ, EVALS) ===
set /p "CONFIRM=Type YES to permanently delete pgvector_data volume: "
if /i not "%CONFIRM%"=="YES" (
    echo Cancelled. No data was deleted.
    pause
    exit /b 0
)

docker rm -f rag-guard-adminer >nul 2>&1
docker compose down -v
echo [OK] Volume wiped. Run .bit_scripts\02_start_db.bat for a clean database.
pause
