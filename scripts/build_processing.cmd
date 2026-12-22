@echo off
REM Build the processing Lambda zip package (also used by the compaction Lambda).
REM Builds in %TEMP% to avoid Google Drive file locking, with Linux wheels.
REM Run from the repository root: scripts\build_processing.cmd
REM Output: dist\processing.zip

setlocal

set ROOT=%~dp0..
set BUILD_DIR=%TEMP%\garmin_processing_build
set OUT=%TEMP%\processing.zip
set FINAL=%ROOT%\dist\processing.zip

echo === Cleaning build directory (%BUILD_DIR%) ===
if exist "%BUILD_DIR%" rmdir /s /q "%BUILD_DIR%"
mkdir "%BUILD_DIR%"
if not exist "%ROOT%\dist" mkdir "%ROOT%\dist"

echo === Installing Linux wheels ===
pip install --quiet --no-cache-dir --ignore-installed --target "%BUILD_DIR%" ^
    --platform manylinux2014_x86_64 --platform manylinux_2_28_x86_64 ^
    --python-version 3.12 --only-binary=:all: --implementation cp ^
    "pyiceberg[pyarrow,glue]>=0.12" "fitdecode>=0.10" "pydantic>=2.7" ^
    "pydantic-settings>=2.3" "structlog>=24.2"
if %ERRORLEVEL% neq 0 (
    echo ERROR: pip install failed.
    exit /b 1
)

echo === Copying source packages ===
xcopy /e /q "%ROOT%\src\common\garmin_analytics_common" "%BUILD_DIR%\garmin_analytics_common\"
xcopy /e /q "%ROOT%\src\analytics\garmin_analytics_analytics" "%BUILD_DIR%\garmin_analytics_analytics\"
xcopy /e /q "%ROOT%\src\processing\garmin_analytics_processing" "%BUILD_DIR%\garmin_analytics_processing\"

echo === Pruning and checking size ===
python "%~dp0prune_package.py" "%BUILD_DIR%"
if %ERRORLEVEL% neq 0 exit /b 1

echo === Creating zip ===
if exist "%OUT%" del "%OUT%"
python "%~dp0zip_lambda.py" "%BUILD_DIR%" "%OUT%"
if %ERRORLEVEL% neq 0 exit /b 1

if exist "%FINAL%" del "%FINAL%"
copy "%OUT%" "%FINAL%" >nul
rmdir /s /q "%BUILD_DIR%"
del "%OUT%"

echo === Done: %FINAL% ===
dir "%FINAL%"
endlocal
