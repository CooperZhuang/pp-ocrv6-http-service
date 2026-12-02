@echo off
REM ============================================================
REM  install_scheduled_task.bat - Register PP-OCRv6 HTTP service
REM  watchdog in Windows Task Scheduler (no admin required).
REM
REM  This is a thin wrapper: all quoting and registration logic
REM  lives in install_scheduled_task.ps1 next to this file.
REM  (A long inline powershell -Command block with continuation
REM   lines broke under cmd.exe: "... was unexpected at this time".)
REM
REM  Usage:
REM    install_scheduled_task.bat           install / reinstall + start now
REM    install_scheduled_task.bat --remove  uninstall
REM ============================================================
setlocal EnableExtensions
cd /d "%~dp0"

set "PS1=%~dp0install_scheduled_task.ps1"
if not exist "%PS1%" (
    echo ERROR: install_scheduled_task.ps1 not found next to this script.
    pause
    exit /b 1
)

set "REMOVE_ARG="
if /i "%~1"=="--remove" set "REMOVE_ARG=-Remove"

powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -ProjectDir "%~dp0.." %REMOVE_ARG%
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
    echo.
    echo Task registration failed with exit code %RC%.
    pause
    exit /b %RC%
)

echo.
echo Starting one watchdog tick now (idempotent) ...
wscript.exe "%~dp0run_watchdog.vbs"

echo.
echo ============================================================
echo  PP-OCRv6 HTTP watchdog task registered (no admin needed):
echo  - Task : PP-OCRv6\PP-OCRv6_HTTP
echo  - Runs : bin\run_watchdog.vbs at logon, then every 5 minutes
echo  - Check: http://127.0.0.1:18010/health
echo  - Logs : logs\watchdog.log (watchdog) + logs\ocr_service.log (service)
echo.
echo  To uninstall later: run this script with --remove
echo ============================================================
pause
exit /b 0
