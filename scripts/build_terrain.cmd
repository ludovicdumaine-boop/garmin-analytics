@echo off
REM Build the terrain Lambda zip package.
REM Builds in %TEMP% to avoid Google Drive file locking, with Linux wheels.
REM Run from the repository root: scripts\build_terrain.cmd
REM Output: dist\terrain.zip

setlocal

set ROOT=%~dp0..
set BUILD_DIR=%TEMP%\garmin_terrain_build
set OUT=%TEMP%\terrain.zip
set FINAL=%ROOT%\dist\terrain.zip

echo === Cleaning build directory (%BUILD_DIR%) ===
if exist "%BUILD_DIR%" rmdir /s /q "%BUILD_DIR%"
mkdir "%BUILD_DIR%"
if not exist "%ROOT%\dist" mkdir "%ROOT%\dist"

echo === Installing Linux wheels ===
pip install --quiet --no-cache-dir --ignore-installed --target "%BUILD_DIR%" ^
    --platform manylinux2014_x86_64 --platform manylinux_2_28_x86_64 ^
    --python-version 3.12 --only-binary=:all: --implementation cp ^
    "pyarrow>=17" "structlog>=24.2"
if %ERRORLEVEL% neq 0 (
    echo ERROR: pip install failed.
    exit /b 1
)

echo === Copying source packages ===
xcopy /e /q "%ROOT%\src\common\garmin_analytics_common" "%BUILD_DIR%\garmin_analytics_common\"
xcopy /e /q "%ROOT%\src\terrain\garmin_analytics_terrain" "%BUILD_DIR%\garmin_analytics_terrain\"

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
