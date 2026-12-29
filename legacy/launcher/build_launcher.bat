@echo off
rem ED Shield Callout - Copyright (C) 2026 Porkenbeans - GPL-3.0-or-later (additional terms: see NOTICE)
setlocal
cd /d "%~dp0"
set "CSC="
if exist "%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not defined CSC if exist "%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe" set "CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if not defined CSC (
  echo .NET Framework 4 csc.exe was not found - nothing to build with.
  exit /b 1
)
"%CSC%" /nologo /target:winexe /optimize+ /win32icon:"..\ed_shield_callout.ico" /out:"..\ED-Shield-Callout.exe" "EDShieldCalloutLauncher.cs"
if errorlevel 1 (
  echo Launcher build failed.
  exit /b 1
)
echo Built ..\ED-Shield-Callout.exe
endlocal
