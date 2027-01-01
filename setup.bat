@echo off
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 (python -m venv .venv) else (py -3 -m venv .venv)
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_shortcut.ps1"
echo Setup complete. Double click Still PPG on Desktop or start.bat.
pause
exit /b 0
:fail
echo Setup failed. Install Python 3.11 or 3.12 and check internet connection.
pause
exit /b 1
