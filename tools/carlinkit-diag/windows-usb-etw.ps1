# Capture low-level USB hub/controller enumeration events with built-in Windows ETW.
# Requires an elevated Windows PowerShell session. No drivers are installed or modified.
param(
    [ValidateRange(10, 300)]
    [int]$DurationSeconds = 60
)
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script in an Administrator PowerShell window.'
}

$session = 'CarlinkitUsbEnumeration'
$stamp = [datetime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
$outDir = Join-Path $env:TEMP "carlinkit-usb-etw-$stamp"
$null = New-Item -ItemType Directory -Path $outDir -Force
$etl = Join-Path $outDir 'usb-enumeration.etl'
$started = $false
try {
    # 'start -ets' creates a temporary realtime trace session with an ETL output.
    & logman start $session -ets -o $etl -nb 64 256 -bs 64
    if ($LASTEXITCODE -ne 0) { throw "Unable to create ETW session: $LASTEXITCODE" }
    $started = $true

    # USBHUB3 sees arrivals, resets, port state changes, and enumeration.
    # UCX and USBXHCI provide additional low-level controller events.
    # 0x693 = Default, USBError, PnP, PartialDataBusTrace,
    #         StateMachine and Enumeration. Level 5 = verbose.
    foreach ($provider in @(
        'Microsoft-Windows-USB-USBHUB3',
        'Microsoft-Windows-USB-UCX',
        'Microsoft-Windows-USB-USBXHCI'
    )) {
        & logman update $session -ets -p $provider 0x693 5
        if ($LASTEXITCODE -ne 0) { throw "Unable to enable provider $provider" }
    }
    Write-Host ''
    Write-Host "USB ETW capture ARMED for $DurationSeconds seconds." -ForegroundColor Green
    Write-Host 'Unplug the V851SE, wait five seconds, then reconnect it.'
    Write-Host "Capture file: $etl"
    Write-Host 'Do not plug two dongle connectors into the laptop simultaneously.'
    Start-Sleep -Seconds $DurationSeconds
} finally {
    if ($started) {
        & logman stop $session -ets
        if ($LASTEXITCODE -ne 0) { Write-Warning 'Could not stop ETW session. Check logman query -ets.' }
    }
    Write-Host "Capture finished. File: $etl"
    Write-Host 'Keep the ETL private; USB events may contain device serial numbers.'
}
