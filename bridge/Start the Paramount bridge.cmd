@echo off
title Paramount bridge. Keep this window open.
cd /d "%~dp0"
if not exist bridge.json (
  echo bridge.json is missing: copy bridge.example.json to bridge.json and fill it in.
  pause
  exit /b
)
python bridge.py run
echo.
echo The bridge stopped. If that was not you, take a photo of this window.
pause
