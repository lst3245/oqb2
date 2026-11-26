@echo off
cd /d "%~dp0"
title OQB Server
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\oqb-server.ps1" -Command Console
if errorlevel 1 (
    echo.
    echo The console stopped because of an error.
    pause
)
