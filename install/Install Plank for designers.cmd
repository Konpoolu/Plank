@echo off
rem The window and the command line that push and pull CAD
if not exist "%~dp0windows.ps1" (
    echo Extract the whole ZIP file first, then start this file in the extracted folder.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" designer %*
pause
