@echo off
title Check the LAN
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0check-lan.ps1"
pause
