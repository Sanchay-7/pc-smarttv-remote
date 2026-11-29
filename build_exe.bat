@echo off
setlocal
title SmartTV EXE Builder & Startup Installer
cd /d "%~dp0"

echo ==========================================================
echo        SmartTV - Build SmartTV.exe & Auto-Start
echo ==========================================================
echo.

rem Find a working Python 3 installation
set "PY="
python --version >nul 2>&1 && set "PY=python"
if not defined PY (
    py -3 --version >nul 2>&1 && set "PY=py -3"
)
if not defined PY (
    echo [!] Python 3 was not found.
    echo     Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
    pause
    exit /b 1
)

for %%F in (server.py tv.html remote.html apps.json) do (
    if not exist "%%F" (
        echo [!] Missing file: %%F
        echo     Place this script inside your SmartTV folder first.
        pause
        exit /b 1
    )
)

rem Stop any running SmartTV.exe so it can be replaced cleanly
taskkill /f /im SmartTV.exe >nul 2>&1

rem Ensure PyInstaller is installed
%PY% -m PyInstaller --version >nul 2>&1
if %errorlevel% neq 0 (
    echo Installing PyInstaller ...
    %PY% -m pip install --upgrade pyinstaller
    if %errorlevel% neq 0 (
        echo [!] Could not install PyInstaller. Check your internet connection.
        pause
        exit /b 1
    )
)

echo.
echo Building SmartTV.exe (no console window) ...
%PY% -m PyInstaller --noconfirm --clean --onefile --noconsole --name "SmartTV" ^
    --add-data "tv.html;." ^
    --add-data "remote.html;." ^
    --add-data "apps.json;." ^
    --distpath . server.py

if not exist "SmartTV.exe" (
    echo.
    echo [!] Build failed. See messages above.
    pause
    exit /b 1
)

rem Clean up build artifacts
rmdir /s /q build >nul 2>&1
del /q SmartTV.spec >nul 2>&1

echo.
echo Registering SmartTV.exe to run automatically on every Windows login ...
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "SmartTV" /t REG_SZ /d "\"%CD%\SmartTV.exe\" --startup" /f >nul

if %errorlevel% equ 0 (
    echo.
    echo ==========================================================
    echo  [OK] SmartTV.exe created and added to Windows Startup!
    echo ==========================================================
    echo  Location : %CD%\SmartTV.exe
    echo  Startup  : Runs automatically every time you log into Windows.
    echo  Disable  : Run uninstall_startup.bat or toggle in Task Manager ^> Startup.
    echo.
    set /p "RUNNOW=Start SmartTV.exe right now? (Y/N): "
    if /i "%RUNNOW%"=="Y" start "" "%CD%\SmartTV.exe"
) else (
    echo [!] SmartTV.exe was built, but the startup entry could not be added.
)
echo.
pause
