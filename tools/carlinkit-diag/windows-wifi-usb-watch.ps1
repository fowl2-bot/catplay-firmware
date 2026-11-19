#Requires -Version 7.0
<#
Host-side observer for a separately approved future USB experiment.
Does not enable ADB, connect ADB, alter USB/Windows Wi-Fi, or access firmware.
A call WITHOUT -SelfTest probes the configured dongle TCP endpoint: do not run
without explicit authorisation. Device identifiers/serials are not printed.
#>
[CmdletBinding()]
param(
  [string]$DongleAddress = '192.168.50.100',
  [ValidateRange(1,65535)][int]$AdbPort = 5555,
  [ValidateRange(1,300)][int]$IntervalSeconds = 3,
  [ValidateRange(1,3600)][int]$Samples = 60,
  [switch]$CheckExistingAdb,
  [switch]$SelfTest
)
$ErrorActionPreference = 'Stop'

function Test-TcpPort {
  param([string]$Address,[int]$Port,[int]$TimeoutMs = 1000)
  $client = [System.Net.Sockets.TcpClient]::new()
  try {
    $async = $client.BeginConnect($Address, $Port, $null, $null)
    if (-not $async.AsyncWaitHandle.WaitOne($TimeoutMs)) { return $false }
    $client.EndConnect($async)
    return $true
  } catch { return $false }
  finally { $client.Dispose() }
}

function Get-ExistingAdbState {
  param([string]$Address,[int]$Port)
  # `adb get-state` can auto-start a local ADB server. This read-only stage
  # must not initiate any daemon, even on the Windows host.
  if ($env:ADB_SERVER_SOCKET -or $env:ANDROID_ADB_SERVER_PORT -or $env:ADB_SERVER_PORT) {
    return 'custom-adb-server-unverified'
  }
  if (-not (Test-TcpPort -Address '127.0.0.1' -Port 5037 -TimeoutMs 300)) {
    return 'adb-server-not-running'
  }
  $proc = [System.Diagnostics.Process]::new()
  try {
    $psi = [System.Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = 'adb'
    $psi.ArgumentList.Add('-s')
    $psi.ArgumentList.Add("${Address}:${Port}")
    $psi.ArgumentList.Add('get-state')
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false
    $proc.StartInfo = $psi
    if (-not $proc.Start()) { return 'unavailable' }
    if (-not $proc.WaitForExit(2500)) {
      $proc.Kill()
      $proc.WaitForExit()
      return 'timeout'
    }
    $output = $proc.StandardOutput.ReadToEnd().Trim()
    if ($proc.ExitCode -eq 0 -and $output -eq 'device') { return 'device' }
    return 'not-connected'
  } catch { return 'unavailable' }
  finally { $proc.Dispose() }
}

function Get-HostUsbSummary {
  try {
    $ids = @(Get-PnpDevice -PresentOnly -ErrorAction Stop |
      ForEach-Object {
        if ($_.InstanceId -match '^USB\\VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})') {
          '{0}:{1}' -f $Matches[1].ToLowerInvariant(), $Matches[2].ToLowerInvariant()
        }
      } | Sort-Object -Unique)
    # No PnP InstanceId, serial, hardware UID, USB path or paired device info.
    return ($ids -join ';')
  } catch { return 'PnP-unavailable' }
}

function Get-RouteInterface {
  param([string]$Address)
  try {
    $choice = Find-NetRoute -RemoteIPAddress $Address -ErrorAction Stop |
      Select-Object -First 1
    if ($null -eq $choice) { return 'no-route' }
    return [string]$choice.InterfaceAlias
  } catch { return 'route-unavailable' }
}

if ($SelfTest) {
  $p = [System.Diagnostics.ProcessStartInfo]::new()
  $p.ArgumentList.Add('arg with whitespace')
  if ($p.ArgumentList.Count -ne 1) { throw 'ArgumentList self-test failed' }
  $example = 'USB\VID_05AC&PID_12A8\PRIVATE_DEVICE_ID'
  if ($example -notmatch '^USB\\VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})') {
    throw 'VID/PID filter self-test failed'
  }
  $safe = '{0}:{1}' -f $Matches[1].ToLowerInvariant(), $Matches[2].ToLowerInvariant()
  if ($safe -ne '05ac:12a8' -or $safe -match 'PRIVATE') { throw 'Identifier redaction failed' }
  Write-Output 'Offline host watcher self-test passed (no TCP, ADB, PnP or route queries)'
  exit 0
}

Write-Output 'timestamp,adb_tcp,existing_adb_state,route_interface,usb_vid_pid_inventory'
for ($n = 0; $n -lt $Samples; $n++) {
  $tcp = Test-TcpPort -Address $DongleAddress -Port $AdbPort
  $adb = if ($CheckExistingAdb -and $tcp) {
    Get-ExistingAdbState -Address $DongleAddress -Port $AdbPort
  } elseif ($CheckExistingAdb) { 'tcp-unreachable' } else { 'not-checked' }
  $iface = Get-RouteInterface -Address $DongleAddress
  $ids = Get-HostUsbSummary
  Write-Output ('{0},{1},{2},{3},"{4}"' -f (Get-Date).ToUniversalTime().ToString('o'),
    $tcp.ToString().ToLowerInvariant(), $adb, $iface, $ids)
  if ($n + 1 -lt $Samples) { Start-Sleep -Seconds $IntervalSeconds }
}
