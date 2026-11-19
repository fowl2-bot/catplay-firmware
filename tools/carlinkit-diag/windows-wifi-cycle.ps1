# Runs entirely within Windows, surviving temporary loss of WSL connectivity.
# Uses saved WLAN profiles; no credentials are read or modified.
param(
 [switch]$Execute,
 [switch]$HttpOnly,
 [switch]$ProbeExistingAdb,
 [switch]$UsbStage1,
 [switch]$Watchdog,
 [switch]$ReadOnlyPilot,
 [switch]$BackupBoot0,
 [switch]$BackupSmallPartitions,
 [switch]$ProbeSecureStorage,
 [switch]$BackupSys,
 [switch]$ProbeNand,
 [ValidateRange(1,492)][int]$SysMaxNewChunks=492,
 [string]$RunId,
 [string]$HomeProfile,
 [string]$TargetProfile = 'VehiConn_5CCD',
 [string]$Interface = 'WiFi',
 [string]$ReportDirectory = '',
 [int]$WatchdogDelaySeconds = 210
)
$ErrorActionPreference = 'Stop'
$root = Join-Path $env:TEMP 'carlinkit-diag-reports'
$null = New-Item -ItemType Directory -Force -Path $root
$me = $PSCommandPath
function Get-WlanProfile {
 $lines = @(netsh wlan show interfaces 2>&1)
 if($LASTEXITCODE -ne 0){ throw 'Cannot inspect Windows WLAN interface' }
 $match = [regex]::Match(($lines -join [Environment]::NewLine), '(?m)^[ \t]*Profile[ \t]*:[ \t]*(.+?)[ \t]*$')
 if(-not $match.Success){return ''}
 return $match.Groups[1].Value.Trim()
}
function Get-WlanAddress {
 return @(Get-NetIPAddress -InterfaceAlias $Interface -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object IPAddress)
}
function Write-Log([string]$message) {
 $line = '[{0}] {1}' -f [DateTime]::Now.ToString('yyyy-MM-dd HH:mm:ss'), $message
 Add-Content -LiteralPath $log -Value $line -Encoding UTF8
 Write-Host $line
}
function Connect-Wlan([string]$profile) {
 $out = @(netsh wlan connect name="$profile" interface="$Interface" 2>&1)
 $code=$LASTEXITCODE
 Write-Log ("WLAN connect request: {0}, exit={1}, detail={2}" -f $profile,$code,(($out -join ' ').Trim()))
 return ($code -eq 0)
}
function Wait-Wlan([string]$profile,[string]$ipPrefix,[int]$seconds) {
 $deadline=[DateTime]::UtcNow.AddSeconds($seconds)
 do {
  if((Get-WlanProfile) -eq $profile) {
   if(-not $ipPrefix){return $true}
   $addresses = @(Get-WlanAddress)
   if(@($addresses | Where-Object { $_.StartsWith($ipPrefix) }).Count -gt 0){return $true}
  }
  Start-Sleep -Seconds 2
 } while([DateTime]::UtcNow -lt $deadline)
 return $false
}

if($ProbeExistingAdb -and -not $HttpOnly){throw 'ProbeExistingAdb requires HttpOnly; never activate ADB during Stage 1'}
if($UsbStage1 -and ($HttpOnly -or $ProbeExistingAdb -or $ReadOnlyPilot -or $BackupBoot0 -or $BackupSmallPartitions -or $ProbeSecureStorage -or $BackupSys -or $ProbeNand)){throw 'UsbStage1 is a separate, bounded temporary-adbd check; cannot combine with other diagnostic flags'}

if($Watchdog) {
 if(-not $RunId -or -not $HomeProfile){throw 'Watchdog requires run ID and original Wi-Fi profile'}
 $log=Join-Path $root ("wifi-cycle-$RunId-watchdog.log")
 $marker=Join-Path $root ("wifi-cycle-$RunId-restored.marker")
 Write-Log "Restoration guard started; delay $WatchdogDelaySeconds s."
 Start-Sleep -Seconds $WatchdogDelaySeconds
 if(Test-Path -LiteralPath $marker){Write-Log 'Main process confirmed restoration. Exiting.';exit 0}
 if((Get-WlanProfile) -eq $HomeProfile){Write-Log 'Original Wi-Fi is currently selected. Exiting.';exit 0}
 Write-Log 'Recovery guard restoring original Wi-Fi.'
 for($i=0;$i -lt 3;$i++) {
  $null=Connect-Wlan $HomeProfile
  if(Wait-Wlan $HomeProfile '' 22){Write-Log 'Guard restored original Wi-Fi.';exit 0}
 }
 Write-Log 'WARNING: guard could not confirm Wi-Fi restoration.'
 exit 2
}

if(-not $RunId){$RunId=[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')}
$log=Join-Path $root ("wifi-cycle-$RunId.log")
$marker=Join-Path $root ("wifi-cycle-$RunId-restored.marker")
$diag=Join-Path $env:TEMP $(if($UsbStage1){'carlinkit-wifi-adb-stage1.ps1'}else{'carlinkit-wifi-adb-test.ps1'})
$diagOutput=Join-Path $root ("wifi-cycle-$RunId-diagnostic.log")
$start=[DateTime]::UtcNow
Write-Log "Beginning wifi cycle: mode=$(if($Execute){'execute'}else{'dry-run'})."
$original=Get-WlanProfile
if(-not $original){throw 'No connected original WLAN profile. Aborting before network switch.'}
if($original -eq $TargetProfile){throw 'Already connected to target; cannot determine safe network restoration.'}
Write-Log "Original Wi-Fi: $original; dongle profile: $TargetProfile."
$profileOutput=@(netsh wlan show profile name="$TargetProfile" interface="$Interface" 2>&1)
if($LASTEXITCODE -ne 0 -or ($profileOutput -join ' ') -notmatch [regex]::Escape($TargetProfile)){throw "Missing saved WLAN profile $TargetProfile."}
if(-not (Test-Path -LiteralPath $diag)){throw "Missing diagnostic at $diag."}
$shell=(Get-Command pwsh.exe -ErrorAction Stop).Source
if(-not $Execute){Write-Log 'Dry-run completed: no connection or dongle state changed.';exit 0}
$restored=$false
$diagExit=-1
$guardStarted=$false
try {
 # Explicitly detached Windows process; it can run when the WSL tunnel is offline.
 $guardArgs = @('-NoLogo','-NoProfile','-File',('"' + $me + '"'),'-Watchdog','-RunId',$RunId,'-HomeProfile',('"' + $original + '"'),'-TargetProfile',('"' + $TargetProfile + '"'),'-Interface',('"' + $Interface + '"'),'-WatchdogDelaySeconds',"$WatchdogDelaySeconds")
 $guard=Start-Process -FilePath $shell -ArgumentList $guardArgs -WindowStyle Hidden -PassThru
 $guardStarted=$true
 Write-Log "Started independent Wi-Fi recovery watchdog, PID $($guard.Id)."
 $null=Connect-Wlan $TargetProfile
 if(-not (Wait-Wlan $TargetProfile '192.168.50.' 60)){throw 'Cannot confirm dongle Wi-Fi association and 192.168.50.x address within 60 seconds.'}
 if($HttpOnly){
  # Health check only: one TCP handshake, no CGI, no ADB, no NAND access.
  $client=[System.Net.Sockets.TcpClient]::new()
  try{
   $pending=$client.BeginConnect('192.168.50.100',80,$null,$null)
   if(-not $pending.AsyncWaitHandle.WaitOne(1800)){throw 'Dongle HTTP TCP port 80 timed out'}
   $client.EndConnect($pending)
   $diagExit=0
   Write-Log 'HTTP-only health check: port 80 reachable, no device commands executed.'
   if($ProbeExistingAdb){
    # Probe ONLY the pre-existing TCP daemon. No CGI, adb connect, or server startup.
    $tcpAdb=[System.Net.Sockets.TcpClient]::new()
    $adbPort='closed-or-timeout'
    try {
     $pending=$tcpAdb.BeginConnect('192.168.50.100',5555,$null,$null)
     if($pending.AsyncWaitHandle.WaitOne(1200)){
      try{$tcpAdb.EndConnect($pending);$adbPort='open'}catch{$adbPort='closed-or-error'}
     }
    }catch{$adbPort='error'}finally{$tcpAdb.Dispose()}
    Write-Log "Read-only existing TCP ADB port 5555: $adbPort."
    $existing='no-existing-host-transport'
    try {
     $listeners=@(Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 5037 -State Listen -ErrorAction SilentlyContinue)
     if($listeners.Count -gt 0){
      $process=Get-Process -Id $listeners[0].OwningProcess -ErrorAction Stop
      if($process.ProcessName -eq 'adb' -and $process.Path -and (Test-Path -LiteralPath $process.Path)){
       $lines=@(& $process.Path devices 2>&1)
       if(@($lines | Where-Object {$_ -match '^192\.168\.50\.100:5555\s+device(?:\s|$)'}).Count -gt 0){$existing='connected'}
      }
     }
    }catch{$existing='unavailable'}
    Write-Log "Read-only existing host ADB transport: $existing."
   }
  }finally{$client.Dispose()}
 }else{
  Write-Log 'Connected to dongle Wi-Fi; running diagnostic script in local Windows PowerShell.'
 $diagArgs=@('-NoLogo','-NoProfile','-File',$diag,'-StartAdb','-NoPrompt')
 if($UsbStage1){$diagArgs+='-UsbOnly'}
 if($ReadOnlyPilot){$diagArgs+='-ReadOnlyPilot'}
 if($BackupBoot0){$diagArgs+='-BackupBoot0'}
 if($BackupSmallPartitions){$diagArgs+='-BackupSmallPartitions'}
 if($ProbeSecureStorage){$diagArgs+='-ProbeSecureStorage'}
 if($BackupSys){$diagArgs+=@('-BackupSys','-SysMaxNewChunks',"$SysMaxNewChunks")}
 if($ProbeNand){$diagArgs+='-ProbeNand'}
 & $shell @diagArgs *> $diagOutput
 $diagExit=$LASTEXITCODE
 Write-Log "Diagnostic exit=$diagExit; output=$diagOutput."
 }
} catch {
 Write-Log "Run error: $($_.Exception.Message)"
} finally {
 Write-Log "Restoring original WLAN profile $original."
 for($i=0;$i -lt 3;$i++) {
  $null=Connect-Wlan $original
  if(Wait-Wlan $original '' 22){$restored=$true;break}
 }
 if($restored) {
  Set-Content -LiteralPath $marker -Value 'Home Wi-Fi restored' -Encoding UTF8
  Write-Log 'Original WLAN profile restored.'
  if($ReportDirectory) {
   try {
    $newest = Get-ChildItem -LiteralPath $root -Filter 'v851se-adb-*.json' -File |
      Where-Object { $_.LastWriteTimeUtc -ge $start.AddSeconds(-5) } |
      Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
    if($newest) {
     $null = New-Item -ItemType Directory -Path $ReportDirectory -Force
     $dest = Join-Path $ReportDirectory $newest.Name
     Copy-Item -LiteralPath $newest.FullName -Destination $dest -Force
     Write-Log "Copied private ADB report to WSL workspace: $dest"
    } else { Write-Log 'No new ADB report found to copy.' }
   } catch { Write-Log "WARNING: optional WSL report copy failed: $($_.Exception.Message)" }
  }
 } else {
  Write-Log 'WARNING: could not confirm Wi-Fi restoration; recovery guard remains armed.'
 }
 Write-Log "Completed: diagExit=$diagExit, restored=$restored, recoveryGuard=$guardStarted."
}
if(-not $restored){exit 3}
if($diagExit -ne 0){exit 2}
exit 0
