@echo off
REM End-to-end check after a deployment. Run from the repository root.
REM   scripts\smoke_test.cmd            sync, processing, terrain, alerts, alarms, dashboard access
REM   scripts\smoke_test.cmd --no-sync  alerts, alarms and dashboard access only
setlocal
set RESULT=0

REM The dashboard's Python 3.12 environment has boto3; the system Python may not.
set PY=%LOCALAPPDATA%\garmin-analytics\venv\Scripts\python.exe
if not exist "%PY%" set PY=python

"%PY%" "%~dp0smoke_test.py" %*
if %ERRORLEVEL% neq 0 set RESULT=1

echo.
echo === Dashboard access ===
call "%~dp0run_dashboard.cmd" verify
if %ERRORLEVEL% neq 0 set RESULT=1

echo.
if %RESULT%==0 (echo Smoke test passed.) else (echo Smoke test FAILED: see the lines above.)
exit /b %RESULT%
