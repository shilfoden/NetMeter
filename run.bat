@echo off
setlocal
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"

if not exist "%PY%" (
    echo Creating virtual environment...
    py -3 -m venv .venv 2>nul
    if not exist "%PY%" python -m venv .venv
)
if not exist "%PY%" (
    echo Python 3.10 or newer was not found. Install it from python.org and try again.
    pause
    exit /b 1
)

echo Checking dependencies...
"%PY%" -m pip install --disable-pip-version-check --no-input -q -r requirements.txt
if errorlevel 1 (
    echo Installing dependencies failed. Check your internet connection and try again.
    pause
    exit /b 1
)

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "main.py" %*
) else (
    start "" "%PY%" "main.py" %*
)
exit /b 0
