@echo off
rem ED Shield Callout - Copyright (C) 2026 Porkenbeans - GPL-3.0-or-later (additional terms: see NOTICE)
setlocal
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
rem No arguments = normal live launch: run under pythonw.exe so no console window stays open
rem (a tray icon lets you test the voice, open the voice picker or quit).
if "%~1"=="" (
  set "PYW=%PY:python.exe=pythonw.exe%"
  if not exist "%PYW%" set "PYW=%PY%"
  start "" "%PYW%" "ed_shield_callout.py"
  endlocal & exit /b 0
)
rem Any arguments = console mode (--verbose, --test-tts, --pick-voice, --diagnose, ...).
title ED Shield Callout
"%PY%" "ed_shield_callout.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo ed_shield_callout exited with code %RC%.
  pause
)
endlocal & exit /b %RC%
