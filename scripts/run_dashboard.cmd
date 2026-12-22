@echo off
REM Start the local dashboard (or verify access, or run its tests).
REM
REM   scripts\run_dashboard.cmd          start the dashboard in your browser
REM   scripts\run_dashboard.cmd verify   check the dashboard role's access to AWS
REM   scripts\run_dashboard.cmd test     run the dashboard's unit tests
REM
REM Uses a Python 3.12 environment outside the repository (Google Drive locks
REM files inside virtual environments). Settings come from dashboard.env.

setlocal

set ROOT=%~dp0..
set VENV=%LOCALAPPDATA%\garmin-analytics\venv
set PY=%VENV%\Scripts\python.exe

if not exist "%ROOT%\dashboard.env" (
    echo ERROR: dashboard.env is missing. Copy dashboard.env.example to dashboard.env and fill it in.
    exit /b 1
)

if not exist "%PY%" (
    echo Creating the Python 3.12 environment ^(first run only, takes a few minutes^)...
    py -3.12 -m venv "%VENV%"
    if errorlevel 1 (
        echo ERROR: Python 3.12 was not found. Install it with: winget install Python.Python.3.12
        exit /b 1
    )
)

"%PY%" -m pip install --quiet --disable-pip-version-check -r "%ROOT%\src\app\requirements.txt"
if errorlevel 1 (
    echo ERROR: could not install the dashboard's dependencies.
    exit /b 1
)

for /f "usebackq eol=# tokens=1,* delims==" %%a in ("%ROOT%\dashboard.env") do set "%%a=%%b"

set PYTHONPATH=%ROOT%\src\common;%ROOT%\src\analytics;%ROOT%\src\datalake;%ROOT%\src\app
cd /d "%ROOT%"

if /i "%~1"=="verify" (
    "%PY%" scripts\verify_dashboard_access.py dist\dashboard_access.txt
    exit /b %ERRORLEVEL%
)

if /i "%~1"=="test" (
    "%PY%" -m pip install --quiet --disable-pip-version-check pytest
    "%PY%" -m pytest tests\unit\datalake tests\unit\app -q -p no:cacheprovider
    exit /b %ERRORLEVEL%
)

"%PY%" -m streamlit run src\app\app.py
endlocal
