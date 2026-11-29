@echo off
setlocal
title SmartTV Firewall Setup
cd /d "%~dp0"

net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Asking for administrator permission ...
    set "SELF=%~f0"
    powershell -NoProfile -Command "Start-Process -FilePath $env:SELF -Verb RunAs"
    exit /b
)

set "PORT=5050"
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "try { (Get-Content -Raw 'apps.json' | ConvertFrom-Json).port } catch { 5050 }"`) do set "PORT=%%P"

echo Allowing SmartTV on TCP port %PORT% for devices on your local subnet only ...
netsh advfirewall firewall delete rule name="SmartTV Remote" >nul 2>&1
netsh advfirewall firewall add rule name="SmartTV Remote" dir=in action=allow protocol=TCP localport=%PORT% profile=any remoteip=localsubnet
if %errorlevel% equ 0 (
    echo.
    echo [OK] Done. Only devices on your local subnet can reach port %PORT%.
    powershell -NoProfile -Command "if (Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object { $_.NetworkCategory -eq 'Public' }) { Write-Host '[Tip] Your Wi-Fi is currently marked Public. For extra safety on untrusted Wi-Fi, set your home Wi-Fi to Private in Windows Settings.' -ForegroundColor Yellow }"
) else (
    echo.
    echo [!] The firewall rule could not be added.
)
echo.
pause
