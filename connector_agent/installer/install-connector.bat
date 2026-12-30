@echo off
rem Bridge connector one-click install (unsigned bundle).
rem Double-click this file in the unzipped bundle. It runs the
rem PowerShell installer next to it, which creates a venv, installs
rem the two runtime packages, optionally pairs, and creates
rem Desktop / Start Menu / Startup shortcuts. No admin rights needed.
rem Windows may warn that this script is unsigned - only run it from
rem a bundle downloaded from your TallyBridge server (verify SHA-256
rem on the connector page first).
setlocal
title Bridge Connector install
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-connector.ps1" %*
set EXITCODE=%ERRORLEVEL%
echo.
if not "%EXITCODE%"=="0" (
  echo Install did not finish. Read the message above, fix it, and run this file again.
) else (
  echo Done. Use the "Bridge Connector" shortcut to start it any time.
)
pause
exit /b %EXITCODE%
