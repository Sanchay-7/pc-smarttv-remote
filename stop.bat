@echo off
title Stop SmartTV
cd /d "%~dp0"

set "PORT=5050"
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "try { (Get-Content -Raw 'apps.json' | ConvertFrom-Json).port } catch { 5050 }"`) do set "PORT=%%P"

echo Stopping SmartTV on port %PORT% ...
powershell -NoProfile -Command "$found = $false; Get-NetTCPConnection -LocalPort %PORT% -State Listen -ErrorAction SilentlyContinue | ForEach-Object { $p = Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue; if ($p -and $p.ProcessName -match '^(python(\d+(\.\d+)*)?|pythonw(\d+(\.\d+)*)?|py|SmartTV)$') { Stop-Process -Id $p.Id -Force; $found = $true; Write-Host ('Stopped SmartTV, process ' + $p.Id) } }; if (-not $found) { Write-Host 'SmartTV was not running.' }"
echo.
echo You can close the TV window yourself with Alt+F4.
ping 127.0.0.1 -n 4 >nul
