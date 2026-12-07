@echo off
setlocal
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"

if not exist "%PY%" (
    py -3 -m venv .venv 2>nul
    if not exist "%PY%" python -m venv .venv
)
if not exist "%PY%" (
    echo Python 3.10 or newer was not found.
    pause
    exit /b 1
)

echo Installing build dependencies...
"%PY%" -m pip install --disable-pip-version-check --no-input -q -r requirements-dev.txt
if errorlevel 1 goto fail

echo Generating application icon...
"%PY%" tools\make_icon.py
if errorlevel 1 goto fail

echo Building NetMeter.exe ...
"%PY%" -m PyInstaller --noconfirm --clean NetMeter.spec
if errorlevel 1 goto fail

echo.
echo Done: dist\NetMeter.exe
pause
exit /b 0

:fail
echo.
echo Build failed. See the messages above.
pause
exit /b 1
