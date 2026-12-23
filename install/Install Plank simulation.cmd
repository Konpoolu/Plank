@echo off
rem plank-sim, which runs a robot program against a simulated machine
if not exist "%~dp0windows.ps1" (
    echo Extract the whole ZIP file first, then start this file in the extracted folder.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" simulation %*
pause
