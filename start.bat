@echo off
setlocal
title SmartTV Console
cd /d "%~dp0"

set "SILENT="
if /i "%~1"=="silent" set "SILENT=1"

rem Find a Python that really works (Microsoft Store stub exists even when Python is not installed).
set "PY_BIN="
set "PY_ARG="
python -c "import sys" >nul 2>&1 && set "PY_BIN=python"
if not defined PY_BIN (
    py -3 -c "import sys" >nul 2>&1 && (set "PY_BIN=py" & set "PY_ARG=-3")
)
if not defined PY_BIN (
    for %%D in ("%LOCALAPPDATA%\Programs\Python" "%ProgramFiles%") do (
        for /d %%V in ("%%~D\Python3*") do (
            if not defined PY_BIN if exist "%%~V\python.exe" (
                "%%~V\python.exe" -c "import sys" >nul 2>&1 && set "PY_BIN=%%~V\python.exe"
            )
        )
    )
)
if not defined PY_BIN goto :nopython

for %%F in (server.py tv.html remote.html apps.json) do (
    if not exist "%%F" (
        echo [!] Missing file: %%F
        echo     Keep all SmartTV files together in one folder.
        goto :fail
    )
)

echo ==========================================================
echo                  SmartTV is starting
echo ==========================================================
echo  Keep this window open while you use the TV.
echo  Status logs are written to server.log
echo.
"%PY_BIN%" %PY_ARG% server.py
set "RC=%errorlevel%"
if "%RC%"=="0" goto :eof

echo.
echo [!] SmartTV stopped with an error, code %RC%. Details are in server.log
goto :fail

:nopython
echo [!] Python 3 was not found.
echo     1. Install it from https://www.python.org/downloads/
echo     2. On the first installer screen, tick "Add python.exe to PATH".
goto :fail

:fail
if not defined SILENT pause
exit /b 1
