@echo off
REM ============================================================
REM  install_scheduled_task.bat - Register PP-OCRv6 HTTP service
REM  as a Windows Task Scheduler task (watchdog, no admin).
REM
REM  The task runs bin\run_watchdog.vbs (hidden) which calls
REM  bin\ensure_running.bat:
REM    - service healthy  -> no-op
REM    - service down     -> start it and wait up to 90 s
REM  Triggers: at logon + repeat every 5 minutes (so a crashed or
REM  manually-closed service is brought back without a reboot).
REM
REM  NO ADMIN REQUIRED: the task runs as the current user at the
REM  root of the Task Scheduler library.
REM
REM  Usage:
REM    install_scheduled_task.bat           install (or reinstall) + start now
REM    install_scheduled_task.bat --remove  uninstall
REM ============================================================

setlocal
cd /d "%~dp0"

REM ====== Project root (script lives in bin\) ======
for %%I in ("%~dp0..") do set "PROJECT_DIR=%%~fI"
set "LAUNCHER=%PROJECT_DIR%\bin\run_watchdog.vbs"
set "ENSURE=%PROJECT_DIR%\bin\ensure_running.bat"

if not exist "%PROJECT_DIR%\ocr_service.py" (
    echo ERROR: Cannot find ocr_service.py in %PROJECT_DIR%
    pause
    exit /b 1
)
if not exist "%LAUNCHER%" (
    echo ERROR: Cannot find run_watchdog.vbs in %PROJECT_DIR%\bin
    pause
    exit /b 1
)

set "TASK_FULL=PP-OCRv6\PP-OCRv6_HTTP"
set "TASK_PATH=\PP-OCRv6\"
set "TASK_NAME=PP-OCRv6_HTTP"

REM ====== Uninstall ======
if /i "%~1"=="--remove" (
    echo Removing task %TASK_NAME% (from folder %TASK_PATH%) ...
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
      "\$t = Get-ScheduledTask -TaskPath '%TASK_PATH%' -TaskName '%TASK_NAME%' -ErrorAction SilentlyContinue;" ^
      "if (\$t) { Unregister-ScheduledTask -InputObject \$t -Confirm:\$false; Write-Host 'Removed.' } else { Write-Host 'Task not found.' }"
    pause
    exit /b 0
)

echo Registering task %TASK_FULL% (at logon + every 5 minutes, no admin needed) ...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '\"%LAUNCHER%\"' -WorkingDirectory '%PROJECT_DIR%';" ^
  "$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME;" ^
  "$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650);" ^
  "$trigger.Repetition = $repeat.Repetition;" ^
  "$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew;" ^
  "Register-ScheduledTask -TaskName '%TASK_FULL%' -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null;" ^
  "Write-Host 'Task %TASK_FULL% registered (logon + 5-min watchdog).'"
if errorlevel 1 (
    echo ERROR: Failed to register the scheduled task.
    pause
    exit /b 1
)

echo.
echo Starting one watchdog tick now (idempotent) ...
wscript.exe "%LAUNCHER%"

echo.
echo ============================================================
echo  PP-OCRv6 HTTP watchdog task registered (no admin needed):
echo  - Task : %TASK_FULL%
echo  - Runs : bin\run_watchdog.vbs at logon, then every 5 minutes
echo  - Check: http://127.0.0.1:18010/health
echo  - Logs : logs\watchdog.log (watchdog) + logs\ocr_service.log (service)
echo.
echo  To uninstall later: run this script with --remove
echo ============================================================
pause
exit /b 0
