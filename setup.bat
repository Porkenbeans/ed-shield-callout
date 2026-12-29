@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv
    if errorlevel 1 goto fail
)
".venv\Scripts\python.exe" -m ensurepip --upgrade
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
if errorlevel 1 goto fail
echo.
echo Ready. Run ED-Shield-Callout.exe. For offline voice models, use the full release bundle.
pause
exit /b 0
:fail
echo.
echo Setup failed. Python 3.12 and the Microsoft Edge WebView2 Runtime are required.
pause
exit /b 1
