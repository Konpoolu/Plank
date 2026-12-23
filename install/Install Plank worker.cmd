@echo off
rem The program that reads pushed designs with Autodesk Inventor
if not exist "%~dp0windows.ps1" (
    echo Extract the whole ZIP file first, then start this file in the extracted folder.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows.ps1" worker %*
pause
