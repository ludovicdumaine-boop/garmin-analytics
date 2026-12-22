@echo off
REM Build the ingestion Lambda zip package.
REM Builds in %TEMP% to avoid Google Drive file-locking issues.
REM Run from the repository root: scripts\build_ingestion.cmd
REM Output: dist\ingestion.zip

setlocal

set ROOT=%~dp0..
set BUILD_DIR=%TEMP%\garmin_lambda_build
set OUT=%TEMP%\ingestion.zip
set FINAL=%ROOT%\dist\ingestion.zip
set ZIPPER=%~dp0zip_lambda.py

echo === Cleaning build directory (%BUILD_DIR%) ===
if exist "%BUILD_DIR%" rmdir /s /q "%BUILD_DIR%"
mkdir "%BUILD_DIR%"
if not exist "%ROOT%\dist" mkdir "%ROOT%\dist"

echo === Installing Linux wheels into build directory ===
pip install ^
    --quiet ^
    --upgrade ^
    --no-cache-dir ^
    --ignore-installed ^
    --target "%BUILD_DIR%" ^
    --platform manylinux2014_x86_64 ^
    --python-version 3.12 ^
    --only-binary=:all: ^
    --implementation cp ^
    "boto3>=1.34" ^
    "pydantic>=2.7,<2.10" ^
    "pydantic-settings>=2.3,<2.10" ^
    "tenacity>=8.3" ^
    "structlog>=24.2"

echo === Installing pure-Python packages ===
pip install ^
    --quiet ^
    --upgrade ^
    --no-cache-dir ^
    --ignore-installed ^
    --target "%BUILD_DIR%" ^
    "requests>=2.31"

if %ERRORLEVEL% neq 0 (
    echo ERROR: pip install failed.
    exit /b 1
)

echo === Copying source packages ===
xcopy /e /q "%ROOT%\src\common\garmin_analytics_common" "%BUILD_DIR%\garmin_analytics_common\"
xcopy /e /q "%ROOT%\src\ingestion\garmin_analytics_ingestion" "%BUILD_DIR%\garmin_analytics_ingestion\"

echo === Creating zip in TEMP ===
if exist "%OUT%" del "%OUT%"
python "%ZIPPER%" "%BUILD_DIR%" "%OUT%"
if %ERRORLEVEL% neq 0 (
    echo ERROR: zip creation failed.
    exit /b 1
)

echo === Copying zip to dist\ ===
if exist "%FINAL%" del "%FINAL%"
copy "%OUT%" "%FINAL%"

echo === Cleaning up TEMP ===
rmdir /s /q "%BUILD_DIR%"
del "%OUT%"

echo === Done: %FINAL% ===
dir "%FINAL%"

endlocal
