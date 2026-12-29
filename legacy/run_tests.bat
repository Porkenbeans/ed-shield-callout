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
echo === 1/3 unit tests (offline memory layout + logic + v1.5.5 + follow-up + edge regressions) ===
"%PY%" -m unittest test_ed_shield_callout.py test_stability_1_5_5.py test_callout_followup.py test_callout_edge_cases.py
if errorlevel 1 goto :fail
echo.
echo === 2/3 state machine dry runs: shields, then hull (expected shield: 90, 80, 70, 60, 50, 40, 30, 20, 10, restored 25/50/75, fully restored; expected hull: 90, 80, 70, 60, 50, 40, 30, 20, 10) ===
rem Use the built-in default config so the run is identical whatever config.json contains.
"%PY%" -c "import json, ed_shield_callout as e; open(r'%TEMP%\ed_shield_callout_default_config.json', 'w', encoding='utf-8').write(json.dumps(e.DEFAULT_CONFIG))"
"%PY%" ed_shield_callout.py --config "%TEMP%\ed_shield_callout_default_config.json" --simulate "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2,0*2,25*2,50*2,75*2,100*2" --no-tts
if errorlevel 1 goto :fail
"%PY%" ed_shield_callout.py --config "%TEMP%\ed_shield_callout_default_config.json" --simulate-hull "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2" --no-tts
if errorlevel 1 goto :fail
echo.
echo === 3/3 speech test (Kokoro open-source voice af_bella, you should hear it) ===
"%PY%" ed_shield_callout.py --test-tts
if errorlevel 1 goto :fail
echo.
echo All offline checks passed. Next: launch Elite, load into your ship, and run:
echo   python ed_shield_callout.py --diagnose
endlocal & exit /b 0
:fail
echo.
echo OFFLINE CHECKS FAILED - see output above.
pause
endlocal & exit /b 1
