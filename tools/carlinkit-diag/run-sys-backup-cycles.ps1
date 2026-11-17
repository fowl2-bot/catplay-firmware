# Sequential, bounded Windows-only read-only sys backup cycles.
# Each cycle has its own watchdog and restores the original Wi-Fi.
# This supervisor stops on any error, zero progress, or failed Wi-Fi restoration.
param(
 [switch]$SelfTest,
 [ValidateRange(1,12)][int]$MaxCycles=10
)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
$backupRoot=Join-Path $env:LOCALAPPDATA 'Carlinkit\private-backups\v851se\sys-readonly'
$reportDir=Join-Path $env:TEMP 'carlinkit-diag-reports'
$logs=Join-Path $reportDir 'sys-backup-supervisor.log'
$null=New-Item -ItemType Directory -Path $reportDir -Force
$cycle=Join-Path $env:TEMP 'carlinkit-wifi-cycle.ps1'
if($SelfTest){
 if($MaxCycles -gt 12){throw 'Unbounded capture loop'}
 Write-Host 'Sys backup supervisor self-test: PASS (no Wi-Fi changes)'
 exit 0
}
if(-not(Test-Path -LiteralPath $cycle -PathType Leaf)){throw 'Wi-Fi cycle script missing'}
$lock=Join-Path $reportDir 'sys-backup-supervisor.lock'
$handle=$null
function Report([string]$Message){
 $line='[{0}] {1}' -f [DateTime]::Now.ToString('yyyy-MM-dd HH:mm:ss'),$Message
 Add-Content -LiteralPath $logs -Value $line -Encoding utf8
 Write-Host $line
}
function Get-CurrentWifi {
 $lines=@(netsh wlan show interfaces 2>&1)
 if($LASTEXITCODE -ne 0){throw 'Cannot query Wi-Fi interface'}
 $m=[regex]::Match(($lines -join [Environment]::NewLine),'(?m)^[ \t]*Profile[ \t]*:[ \t]*(.+?)[ \t]*$')
 if(-not $m.Success){throw 'No current Wi-Fi profile'}
 return $m.Groups[1].Value.Trim()
}
function Read-Status {
 $file=Join-Path $backupRoot 'status.json'
 if(-not(Test-Path -LiteralPath $file -PathType Leaf)){return $null}
 return Get-Content -LiteralPath $file -Raw|ConvertFrom-Json
}
try{
 $handle=[System.IO.File]::Open($lock,[System.IO.FileMode]::OpenOrCreate,[System.IO.FileAccess]::ReadWrite,[System.IO.FileShare]::None)
 $homeWifi=Get-CurrentWifi
 if($homeWifi -eq 'VehiConn_5CCD'){throw 'Already connected to dongle; refusing to guess restoration profile'}
 Report "Starting bounded read-only sys backup on Windows; up to $MaxCycles cycles"
 $pwsh=(Get-Command pwsh.exe -ErrorAction Stop).Source
 $done=$false
 for($index=1;$index -le $MaxCycles;$index++){
  $before=Read-Status
  if($before -and $before.status -in @('two-passes-match','changed-live-ubi')){
   Report "Capture complete: $($before.status), pass1=$($before.pass1Chunks), pass2=$($before.pass2Chunks), different=$($before.differentChunks)"
   $done=$true
   break
  }
  $oldCount=if($before){[int]$before.pass1Chunks+[int]$before.pass2Chunks}else{0}
  $run='sys-'+[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')+'-'+$index
  Report "Cycle $index started; checkpoint chunks=$oldCount"
  $reports='\\wsl.localhost\Ubuntu\home\user\src\catplay-firmware\tools\carlinkit-diag\reports\v851se\adb'
  # ReportDirectory is optional: if WSL is unavailable, retain on Windows.
  & $pwsh -NoLogo -NoProfile -File $cycle -Execute -BackupSys -RunId $run -ReportDirectory $reports
  $code=$LASTEXITCODE
  if((Get-CurrentWifi) -ne $homeWifi){
   throw "Cycle $index did not confirm original Wi-Fi restoration; aborting"
  }
  if($code -ne 0){throw "Wi-Fi/ADB cycle $index failed with exit $code; aborting"}
  $after=Read-Status
  if(-not $after){throw "Cycle $index produced no checkpoint status"}
  $newCount=[int]$after.pass1Chunks+[int]$after.pass2Chunks
  if($newCount -le $oldCount -and $after.status -notin @('two-passes-match','changed-live-ubi')){
   throw "Cycle $index produced no new valid chunks; aborting"
  }
  Report "Cycle $index completed: pass1=$($after.pass1Chunks)/492, pass2=$($after.pass2Chunks)/492, state=$($after.status)"
  if($after.status -in @('two-passes-match','changed-live-ubi')){
   Report 'Both read passes complete (live UBI can change between passes)'
   $done=$true
   break
  }
 }
 if(-not $done){Report "Stopped at explicit $MaxCycles-cycle limit; resume later with verified checkpoints"}
}finally{
 if($handle){$handle.Dispose()}
}
