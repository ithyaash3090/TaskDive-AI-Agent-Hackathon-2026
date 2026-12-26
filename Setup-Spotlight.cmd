@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -u scripts\setup_spotlight.py
) else (
    where py >nul 2>&1
    if errorlevel 1 (
        python -u scripts\setup_spotlight.py
    ) else (
        py -3 -u scripts\setup_spotlight.py
    )
)
if errorlevel 1 (
    echo Setup failed. Check the message above and use Python 3.12 x64 on Windows.
    pause
    exit /b 1
)
echo Starting Spotlight. Press Ctrl+Space to show or hide it.
start "" ".venv\Scripts\pythonw.exe" -m taskdive.hud --background
