@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0run_demo.ps1"
if errorlevel 1 (
    echo Startup failed. Read the message above.
    pause
    exit /b 1
)
