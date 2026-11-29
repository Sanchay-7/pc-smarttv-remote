@echo off
title Remove SmartTV Auto-Start
echo Removing SmartTV from Windows Startup ...
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "SmartTV" /f >nul 2>&1
if %errorlevel% equ 0 (
    echo [OK] SmartTV will no longer run automatically on startup.
) else (
    echo SmartTV was not registered in Windows Startup.
)
echo.
pause
