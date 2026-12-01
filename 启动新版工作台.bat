@echo off
cd /d "%~dp0"
if exist ".runtime\venv\Scripts\pythonw.exe" (
    start "" ".runtime\venv\Scripts\pythonw.exe" "桌面程序\main.py"
) else (
    echo [Error] .runtime\venv not found. Please run uv venv setup first.
    pause
)
