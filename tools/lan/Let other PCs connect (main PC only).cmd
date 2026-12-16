@echo off
title Let other PCs connect
rem Adds one Windows Firewall rule: other PCs on the same LAN may open Paramount Studios (port 8460) on this PC.
net session >nul 2>&1
if errorlevel 1 (
  echo Windows asks for permission now. Press Yes.
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "Get-NetFirewallRule -DisplayName 'Paramount Studios (LAN)' -ErrorAction SilentlyContinue | Remove-NetFirewallRule;" ^
 "New-NetFirewallRule -DisplayName 'Paramount Studios (LAN)' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8460 -RemoteAddress LocalSubnet -Profile Any | Out-Null;" ^
 "$b = Get-NetFirewallApplicationFilter | Where-Object { $_.Program -like '*RedPhoto Studio*python.exe' } | Get-NetFirewallRule | Where-Object { $_.Action -eq 'Block' -and $_.Direction -eq 'Inbound' };" ^
 "if ($b) { $b | Disable-NetFirewallRule };" ^
 "if (Get-NetFirewallRule -DisplayName 'Paramount Studios (LAN)' -ErrorAction SilentlyContinue) { Write-Host 'Done. Other PCs on this LAN can open Paramount Studios now.' } else { Write-Host 'It did not work. Take a photo of this window.' }"
pause
