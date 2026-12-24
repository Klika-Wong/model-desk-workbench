@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-workbench.ps1" -Gateway
if errorlevel 1 (
    pause
    exit /b 1
)
