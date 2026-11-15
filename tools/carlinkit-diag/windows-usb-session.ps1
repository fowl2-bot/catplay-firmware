# One interactive, non-destructive USB capture session. No admin or usbipd required.
# Run in PowerShell BEFORE connecting one dongle; records baseline, then 3 snapshots.
param(
    [ValidatePattern('^[A-Za-z0-9_-]{1,50}$')]
    [string]$Tag = 'dongle',
    [string]$OutputDir = '.'
)
$ErrorActionPreference = 'Stop'
$script = Join-Path $PSScriptRoot 'windows-usb-snapshot.ps1'
if (-not (Test-Path -LiteralPath $script)) { throw 'windows-usb-snapshot.ps1 not found beside this script' }
$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
$dir = Join-Path $OutputDir ("usb-$Tag-$stamp")
$null = New-Item -Path $dir -ItemType Directory -Force
$baseline = Join-Path $dir 'before.json'
& $script -Output $baseline
Write-Host ''
Write-Host 'Baseline captured. CONNECT ONE DONGLE using ONE USB plug, wait for its LED or boot, then press Enter.'
Write-Host 'Do NOT connect both plugs simultaneously. Do NOT use recovery/reset button combinations.'
$null = Read-Host 'Press Enter AFTER plugging it in'
$times = @(0, 3, 10)
$last = 0
foreach ($seconds in $times) {
    if ($seconds -gt $last) { Start-Sleep -Seconds ($seconds - $last) }
    $file = Join-Path $dir ("after-$seconds" + 's.json')
    Write-Host "`nSnapshot at +$seconds seconds:"
    & $script -Output $file -Baseline $baseline
    $last = $seconds
}
Write-Host ''
Write-Host "Session saved to: $dir"
Write-Host 'Keep all JSON files. The InstanceId may contain a real USB serial number.'
Write-Host 'Tell me the dongle (V851SE or AX1800), USB-A or USB-C plug, and whether it lit up.'
