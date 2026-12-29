@echo off
rem ED Shield Callout - Copyright (C) 2026 Porkenbeans - GPL-3.0-or-later (additional terms: see NOTICE)
setlocal
title ED Shield Callout - Voice Picker
cd /d "%~dp0"
set "PY="
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY for /f "delims=" %%i in ('where python 2^>nul') do if not defined PY set "PY=%%i"
if not defined PY for /f "delims=" %%i in ('py -3.12 -c "import sys;print(sys.executable)" 2^>nul') do if not defined PY set "PY=%%i"
if not defined PY (
  echo Python 3.12 was not found. Install Python 3.12 or put its python.exe path in this file.
  pause
  endlocal & exit /b 2
)
"%PY%" "ed_shield_callout.py" --pick-voice %*
set "RC=%ERRORLEVEL%"
echo.
pause
endlocal & exit /b %RC%
