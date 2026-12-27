@echo off
chcp 65001 >nul
cd /d "%~dp0"
.venv\Scripts\python.exe -B scripts\launch_workbench.py %*
if errorlevel 1 pause
