@echo off
rem Starts RedPhoto Studio. Keep this window open while the studio is working.
cd /d "%~dp0"
title RedPhoto Studio
where python >nul 2>nul
if %errorlevel%==0 (
  python server.py
) else (
  py -3 server.py
)
echo.
echo RedPhoto Studio stopped. Press any key to close this window.
pause >nul
