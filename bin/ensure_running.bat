@echo off
REM ============================================================
REM  ensure_running.bat - Idempotent start/health-check for the
REM  PP-OCRv6 local HTTP OCR service.
REM
REM  - Service healthy  -> does nothing, exit 0
REM  - Service down     -> starts it hidden, waits, exit 0/1
REM
REM  Called by the Windows Task Scheduler watchdog (every 5 min)
REM  and by the Thailand invoice mailbox program before a batch.
REM
REM  Usage: ensure_running.bat [wait_seconds]
REM ============================================================
setlocal EnableExtensions
cd /d "%~dp0.."
chcp 65001 >nul

set "WAIT=%~1"
if "%WAIT%"=="" set "WAIT=90"

set "PYTHON_EXE=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"

"%PYTHON_EXE%" "%CD%\bin\ensure_running.py" --wait %WAIT%
set "RC=%ERRORLEVEL%"
exit /b %RC%
