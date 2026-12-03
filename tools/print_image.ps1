# Prints one picture on a Windows printer, the page filled edge to edge (or fitted inside the printable area).
# RedPhoto Studio calls it for every print; the picture is already cut to the paper's shape.
# Prints "OK <paper> <printer>" or an error line, and exits 1 on error.
param(
  [Parameter(Mandatory = $true)][string]$File,
  [string]$Printer = '',
  [string]$DocName = 'RedPhoto Studio',
  [int]$Copies = 1,
  [double]$WidthIn = 4,
  [double]$HeightIn = 6,
  [string]$PaperName = '',
  [switch]$Borderless,
  [string]$ToFile = ''
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$img = $null
try {
  $img = [System.Drawing.Image]::FromFile($File)
  $pd = New-Object System.Drawing.Printing.PrintDocument
  if ($Printer) { $pd.PrinterSettings.PrinterName = $Printer }
  if (-not $pd.PrinterSettings.IsValid) { throw "printer not found: $Printer" }
  $pd.DocumentName = $DocName
  $pd.PrinterSettings.Copies = [int16][math]::Max(1, $Copies)
  $pd.PrintController = New-Object System.Drawing.Printing.StandardPrintController
  $w = [int][math]::Round([math]::Min($WidthIn, $HeightIn) * 100)
  $h = [int][math]::Round([math]::Max($WidthIn, $HeightIn) * 100)
  $chosen = $null
  if ($PaperName) { foreach ($ps in $pd.PrinterSettings.PaperSizes) { if ($ps.PaperName -eq $PaperName) { $chosen = $ps; break } } }
  if (-not $chosen) {
    foreach ($ps in $pd.PrinterSettings.PaperSizes) {
      $a = [math]::Min($ps.Width, $ps.Height); $b = [math]::Max($ps.Width, $ps.Height)
      if ([math]::Abs($a - $w) -le 8 -and [math]::Abs($b - $h) -le 8) { $chosen = $ps; break }
    }
  }
  if (-not $chosen) { $chosen = New-Object System.Drawing.Printing.PaperSize('Custom', $w, $h) }
  $pd.DefaultPageSettings.PaperSize = $chosen
  $pd.DefaultPageSettings.Landscape = ($img.Width -gt $img.Height)
  $pd.DefaultPageSettings.Margins = New-Object System.Drawing.Printing.Margins(0, 0, 0, 0)
  $pd.OriginAtMargins = $false
  if ($ToFile) { $pd.PrinterSettings.PrintToFile = $true; $pd.PrinterSettings.PrintFileName = $ToFile }
  $script:full = [bool]$Borderless
  $script:pic = $img
  $pd.add_PrintPage({
    param($s, $e)
    $g = $e.Graphics
    $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $pb = $e.PageBounds
    if ($script:full) {
      $hx = $e.PageSettings.HardMarginX; $hy = $e.PageSettings.HardMarginY
      $rect = New-Object System.Drawing.RectangleF((-$hx), (-$hy), $pb.Width, $pb.Height)
    } else {
      $pa = $e.PageSettings.PrintableArea
      $aw = $pa.Width; $ah = $pa.Height
      if ($e.PageSettings.Landscape) { $aw = $pa.Height; $ah = $pa.Width }
      $k = [math]::Min($aw / $script:pic.Width, $ah / $script:pic.Height)
      $dw = $script:pic.Width * $k; $dh = $script:pic.Height * $k
      $rect = New-Object System.Drawing.RectangleF((($aw - $dw) / 2), (($ah - $dh) / 2), $dw, $dh)
    }
    $g.DrawImage($script:pic, $rect)
    $e.HasMorePages = $false
  })
  $pd.Print()
  Write-Output ("OK " + $chosen.PaperName + " | " + $pd.PrinterSettings.PrinterName)
  exit 0
} catch {
  Write-Output ("ERROR " + $_.Exception.Message)
  exit 1
} finally {
  if ($img) { $img.Dispose() }
}
