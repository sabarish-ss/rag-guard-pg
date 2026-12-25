@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0\.."

set "PORTS=%~1"
if "%PORTS%"=="" set "PORTS=8000 8001 8080"

echo === [rag-guard-pg] Kill Processes on Ports: %PORTS% ===

for %%P in (%PORTS%) do (
    set "FOUND=0"
    for /f "tokens=5" %%A in ('netstat -ano ^| findstr /r /c:":%%P .*LISTENING"') do (
        set "PID=%%A"
        if not "!PID!"=="0" (
            echo Killing PID !PID! on port %%P...
            taskkill /F /PID !PID! >nul 2>&1
            if errorlevel 1 (
                echo   [WARN] Could not kill PID !PID! (may need admin or already exited).
            ) else (
                echo   [OK] Killed PID !PID! on port %%P.
            )
            set "FOUND=1"
        )
    )
    if "!FOUND!"=="0" (
        echo Port %%P: no listening process found.
    )
)

echo [DONE] Port cleanup complete.
pause
