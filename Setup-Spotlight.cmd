@echo off
setlocal
cd /d "%~dp0"
echo Setting up local Qwen 3B and Qwen3-VL 4B, Ctrl+Space at sign-in and automatic GitHub main updates.
echo Use --no-startup to install the models without enabling the tray or updates.
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -u scripts\setup_spotlight.py %*
) else (
    where py >nul 2>&1
    if errorlevel 1 (
        python -u scripts\setup_spotlight.py %*
    ) else (
        py -3 -u scripts\setup_spotlight.py %*
    )
)
if errorlevel 1 (
    echo Setup failed. Check the message above and use Python 3.12 x64 on Windows.
    pause
    exit /b 1
)
echo Setup complete.
