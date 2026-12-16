# Lists the studio's PCs and their shared folders. It only looks: it opens, copies and changes nothing, and tries no
# passwords. check-lan.ps1 [-Only <address or name>,...] [-Out <folder>]
param([string[]]$Only = @(), [string]$Out = '')
$ErrorActionPreference = 'SilentlyContinue'
if (-not $Out) { $Out = Split-Path -Parent $MyInvocation.MyCommand.Path }
$file = Join-Path $Out ("LAN check " + (Get-Date -Format 'yyyy-MM-dd HH-mm') + '.txt')
$lines = New-Object System.Collections.Generic.List[string]
function Write-Both($t) { Write-Host $t; $lines.Add([string]$t) }

Write-Both "LAN check, $(Get-Date -Format 'd MMM yyyy HH:mm'), from this PC: $env:COMPUTERNAME"
$mine = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.AddressState -eq 'Preferred' })
$net = @()
foreach ($a in $mine) {
  $if = Get-NetAdapter -InterfaceIndex $a.InterfaceIndex
  if (-not $if -or $if.Status -ne 'Up') { continue }
  $kind = (Get-NetConnectionProfile -InterfaceIndex $a.InterfaceIndex).NetworkCategory
  Write-Both ("  {0}  {1}  ({2}{3})" -f $a.IPAddress, $if.Name, $if.InterfaceDescription, $(if ($kind) { ", $kind network" } else { '' }))
  if ($a.IPAddress -like '169.254.*') { Write-Both '     This address means the cable is in, but the network gave no address. Give this PC an address like the other PCs have.' }
  elseif ($if.Virtual -ne $true -and $if.InterfaceDescription -notmatch 'Hyper-V|VMware|VirtualBox|WSL|Bluetooth') { $net += ($a.IPAddress -replace '\.\d+$', '') }
}
$net = @($net | Select-Object -Unique)

if ($Only.Count) { $up = $Only }
else {
  if (-not $net.Count) { Write-Both 'No LAN found. Put the cable in and run this again.' }
  Write-Both ''
  Write-Both 'Looking for PCs...'
  $all = foreach ($n in $net) { 1..254 | ForEach-Object { "$n.$_" } }
  # a PC may refuse a ping and still share folders: both are tried, all at the same time
  $pings = @{}; $tcps = @{}
  foreach ($ip in $all) {
    $pings[$ip] = (New-Object Net.NetworkInformation.Ping).SendPingAsync($ip, 1500)
    $c = New-Object Net.Sockets.TcpClient; $tcps[$ip] = @($c, $c.ConnectAsync($ip, 445))
  }
  Start-Sleep -Milliseconds 3000
  $up = @($all | Where-Object { ($pings[$_].Status -eq 'RanToCompletion' -and $pings[$_].Result.Status -eq 'Success') -or $tcps[$_][0].Connected })
  foreach ($t in $tcps.Values) { $t[0].Close() }
}

function Test-Port($ip, $port) {
  $c = New-Object Net.Sockets.TcpClient
  try { $ok = $c.ConnectAsync($ip, $port).Wait(1200) -and $c.Connected } catch { $ok = $false }
  $c.Close(); return $ok
}
$n = 0; $sharing = 0
foreach ($ip in $up) {
  $n++
  $name = ''
  try { $name = [Net.Dns]::GetHostEntry($ip).HostName } catch {}
  if (-not $name -or $name -eq $ip) { $m = (nbtstat -A $ip | Select-String '^\s*(\S+)\s+<00>\s+UNIQUE'); if ($m) { $name = $m[0].Matches[0].Groups[1].Value } }
  if (-not $name) { $name = '(no name)' }
  $tag = if ($mine.IPAddress -contains $ip) { '  <- this PC' } else { '' }
  Write-Both ''
  Write-Both "$n. $name   $ip$tag"
  if (Test-Port $ip 8460) { Write-Both '     Paramount Studios is open here (the main PC)' }
  if (-not (Test-Port $ip 445)) { Write-Both '     Shares no folders (or its firewall says no). It can be a printer, router or phone.'; continue }
  $said = net view "\\$ip" /all 2>&1 | Out-String
  if ($LASTEXITCODE -ne 0) {
    $why = if ($said -match '\b5\b') { 'It asks for a Windows login first: open \\' + $ip + ' in File Explorer and sign in, then run this again.' } else { ($said -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -First 1) }
    Write-Both "     Folders could not be listed. $why"; continue
  }
  $got = $false
  foreach ($l in $said -split "`r?`n") {
    if ($l -match '^(.+?)\s{2,}(Disk|Platte|Disque)\b') {
      $s = $Matches[1].Trim()
      if ($s -match '\$$') { continue }
      $got = $true; $sharing++
      $p = "\\$ip\$s"
      $in = @(Get-ChildItem -LiteralPath $p -Directory -ErrorAction SilentlyContinue -ErrorVariable bad | Select-Object -First 41)
      if ($bad) { Write-Both "     $p   (cannot be opened from here)" }
      else {
        Write-Both "     $p"
        foreach ($d in $in | Select-Object -First 40) { Write-Both "          $($d.Name)" }
        if ($in.Count -gt 40) { Write-Both '          and more' }
      }
    }
  }
  if (-not $got) { Write-Both '     On, but shares no folders.' }
}
Write-Both ''
Write-Both "$n found, $sharing shared folders."
$lines | Out-File -LiteralPath $file -Encoding utf8
Write-Host "Saved: $file"
