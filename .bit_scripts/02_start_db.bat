@echo off
setlocal
cd /d "%~dp0\.."

echo === [rag-guard-pg] Start PostgreSQL 17 + pgvector ===

docker info >nul 2>&1
if errorlevel 1 (
    echo Docker daemon not running. Attempting to start Docker Desktop...
    if exist "%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe" (
        start "" "%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe"
    ) else if exist "C:\Program Files\Docker\Docker\Docker Desktop.exe" (
        start "" "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    ) else (
        echo [ERROR] Docker Desktop not found. Start Docker manually and retry.
        pause
        exit /b 1
    )

    echo Waiting for Docker daemon...
    for /l %%i in (1,1,30) do (
        docker info >nul 2>&1 && goto :docker_ready
        timeout /t 2 /nobreak >nul
    )
    echo [ERROR] Docker daemon did not become ready within 60s.
    pause
    exit /b 1
)

:docker_ready
echo Starting pgvector/pgvector:pg17 container...
docker compose up -d
if errorlevel 1 goto :fail

echo Waiting for Postgres healthcheck...
for /l %%i in (1,1,20) do (
    for /f "delims=" %%h in ('docker compose ps --format "{{.Health}}" 2^>nul') do (
        if /i "%%h"=="healthy" goto :healthy
    )
    timeout /t 2 /nobreak >nul
)

:healthy
docker compose ps
echo.
echo [OK] PostgreSQL + pgvector is ready on localhost:5432.
pause
exit /b 0

:fail
echo [ERROR] docker compose up -d failed.
pause
exit /b 1
