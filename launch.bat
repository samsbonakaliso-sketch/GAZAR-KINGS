@echo off
REM GAZAR AI HYBRID - Windows Launcher
REM This script launches the GAZAR AI HYBRID application

echo Starting GAZAR AI HYBRID...
echo.

REM Check if running from source or installed
if exist "main.py" (
    echo Running from source...
    python main.py %*
) else if exist "GAZAR AI HYBRID.exe" (
    echo Running installed executable...
    "GAZAR AI HYBRID.exe" %*
) else (
    echo ERROR: Could not find main.py or GAZAR AI HYBRID.exe
    echo Please run from the project directory or install the application.
    pause
    exit /b 1
)

echo.
echo GAZAR AI HYBRID has exited.