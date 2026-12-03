# Optional: start RedPhoto Studio by itself when this Windows user signs in.
# Run once:  powershell -ExecutionPolicy Bypass -File tools\install_startup.ps1
# Remove:    powershell -ExecutionPolicy Bypass -File tools\install_startup.ps1 -Remove
param([switch]$Remove)
$root = Split-Path -Parent $PSScriptRoot
$link = Join-Path ([Environment]::GetFolderPath('Startup')) 'RedPhoto Studio.lnk'
if ($Remove) {
  if (Test-Path $link) { Remove-Item $link -Confirm:$false; Write-Output "Removed $link" } else { Write-Output 'Not installed.' }
  exit 0
}
$sh = New-Object -ComObject WScript.Shell
$s = $sh.CreateShortcut($link)
$s.TargetPath = Join-Path $root 'start.bat'
$s.WorkingDirectory = $root
$s.WindowStyle = 7
$s.Save()
Write-Output "RedPhoto Studio will start when you sign in: $link"
