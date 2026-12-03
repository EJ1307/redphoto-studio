# RedPhoto Studio camera link: sends every new photo from a folder on THIS computer to the studio's hub PC.
# Use it when the camera is plugged into another computer than the hub. Point the camera software (EOS Utility,
# Nikon NX Tether, digiCamControl, Capture One, Lightroom) at the folder this window shows, and keep it open.
# Download a ready one from the hub: Settings, Computers, Camera on another computer.
param(
  [Parameter(Mandatory = $true)][string]$Hub,
  [int]$Station = 1,
  [Parameter(Mandatory = $true)][string]$Key,
  [string]$Folder = "$env:USERPROFILE\Pictures\RedPhoto Camera",
  [switch]$Once
)
$ErrorActionPreference = 'Continue'
$inv = [Globalization.CultureInfo]::InvariantCulture
New-Item -ItemType Directory -Force -Path $Folder | Out-Null
$stateFile = Join-Path $Folder '.redphoto-sent.txt'
$sent = @{}
if (Test-Path -LiteralPath $stateFile) { Get-Content -LiteralPath $stateFile | ForEach-Object { $sent[$_] = 1 } }
$exts = @('.jpg', '.jpeg', '.png', '.tif', '.tiff', '.heic', '.cr2', '.cr3', '.nef', '.arw', '.raf', '.dng', '.orf', '.rw2', '.pef', '.srw')
$raw = @('.cr2', '.cr3', '.nef', '.arw', '.raf', '.dng', '.orf', '.rw2', '.pef', '.srw')
$oldBefore = (Get-Date).AddMinutes(-30)
$seen = @{}
$fails = @{}
Add-Type -AssemblyName System.Net.Http
$client = New-Object System.Net.Http.HttpClient
$client.Timeout = [TimeSpan]::FromMinutes(5)
Write-Host ''
Write-Host '  RedPhoto camera link'
Write-Host "  Camera folder : $Folder"
Write-Host "  Studio hub    : $Hub (station $Station)"
Write-Host '  Point the camera software at the camera folder. Keep this window open while shooting.'
Write-Host ''

function Send-Photo($f) {
  $bytes = [System.IO.File]::ReadAllBytes($f.FullName)
  $req = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Post, "$Hub/api/link/upload")
  $req.Content = New-Object System.Net.Http.ByteArrayContent(, $bytes)
  $req.Headers.Add('X-Link-Key', $Key)
  $req.Headers.Add('X-Station', "$Station")
  $req.Headers.Add('X-File-Name', [Uri]::EscapeDataString($f.Name))
  $req.Headers.Add('X-File-Mtime', ([DateTimeOffset]::new($f.LastWriteTimeUtc).ToUnixTimeMilliseconds() / 1000.0).ToString($inv))
  $req.Headers.Add('X-Client-Now', ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0).ToString($inv))
  $resp = $client.SendAsync($req).Result
  return @{ Code = [int]$resp.StatusCode; Body = $resp.Content.ReadAsStringAsync().Result }
}

$first = $true
while ($true) {
  try {
    $files = Get-ChildItem -LiteralPath $Folder -Recurse -File -ErrorAction SilentlyContinue |
      Where-Object { ($exts -contains $_.Extension.ToLower()) -and -not $_.Name.StartsWith('.') }
    foreach ($f in $files) {
      $id = "$($f.FullName)|$($f.Length)|$($f.LastWriteTimeUtc.Ticks)"
      if ($sent.ContainsKey($id)) { continue }
      if ($first -and $f.LastWriteTime -lt $oldBefore) { $sent[$id] = 1; continue }        # already there before
      $prev = $seen[$f.FullName]
      if (-not $prev -or $prev.Id -ne $id) { $seen[$f.FullName] = @{ Id = $id; N = 0 }; continue }
      $prev.N++
      if ($prev.N -lt 2 -or $f.Length -eq 0) { continue }                                     # still being written
      if ($raw -contains $f.Extension.ToLower()) {                                           # RAW + JPEG: the JPEG goes
        $stem = Join-Path $f.DirectoryName $f.BaseName
        if ((Test-Path -LiteralPath "$stem.jpg") -or (Test-Path -LiteralPath "$stem.JPG") -or (Test-Path -LiteralPath "$stem.jpeg")) {
          $sent[$id] = 1; Add-Content -LiteralPath $stateFile -Value $id; continue
        }
      }
      try {
        $r = Send-Photo $f
        if ($r.Code -ge 200 -and $r.Code -lt 300) {
          $sent[$id] = 1; Add-Content -LiteralPath $stateFile -Value $id
          Write-Host ("{0}  sent {1}" -f (Get-Date -Format 'HH:mm:ss'), $f.Name)
        } elseif ($r.Code -eq 403) {
          Write-Host 'The hub refused the key. Download the camera link again from Settings on the hub.'
          Start-Sleep -Seconds 10
        } elseif ($r.Code -eq 400) {
          $fails[$id] = 1 + [int]$fails[$id]
          Write-Host ("{0}  the hub could not take {1}: {2}" -f (Get-Date -Format 'HH:mm:ss'), $f.Name, $r.Body)
          if ($fails[$id] -ge 3) { $sent[$id] = 1; Add-Content -LiteralPath $stateFile -Value $id }
        } else {
          Write-Host ("{0}  hub answered {1}, trying again" -f (Get-Date -Format 'HH:mm:ss'), $r.Code)
          Start-Sleep -Seconds 3
        }
      } catch {
        Write-Host ("{0}  hub not reachable, trying again ({1})" -f (Get-Date -Format 'HH:mm:ss'), $_.Exception.GetBaseException().Message)
        Start-Sleep -Seconds 3
      }
    }
    $first = $false
  } catch {
    Write-Host "error: $($_.Exception.Message)"
  }
  if ($Once -and -not ($seen.Values | Where-Object { $_.N -lt 2 })) { break }
  Start-Sleep -Milliseconds 1000
}
