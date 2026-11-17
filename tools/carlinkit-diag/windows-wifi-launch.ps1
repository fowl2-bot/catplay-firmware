# Start the self-restoring Windows Wi-Fi cycle in an independent Windows process.
# Safe to call from tmux/WSL: the caller returns before any WLAN switch.
param(
 [switch]$DryRun,
 [switch]$HttpOnly,
 [switch]$ReadOnlyPilot,
 [switch]$BackupBoot0,
 [switch]$BackupSmallPartitions,
 [switch]$ProbeSecureStorage,
 [switch]$BackupSys,
 [switch]$ProbeNand,
 [ValidateRange(1,492)][int]$SysMaxNewChunks=492,
 [string]$ReportDirectory = '\\wsl.localhost\Ubuntu\home\user\src\catplay-firmware\tools\carlinkit-diag\reports\v851se\adb'
)
$ErrorActionPreference='Stop'
$root=Join-Path $env:TEMP 'carlinkit-diag-reports'
$null=New-Item -ItemType Directory -Path $root -Force
$script=Join-Path $env:TEMP 'carlinkit-wifi-cycle.ps1'
if(-not(Test-Path -LiteralPath $script)){throw "Missing local Wi-Fi automation: $script"}
$pwsh=(Get-Command pwsh.exe -ErrorAction Stop).Source
$id=[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')+'-auto'
$arguments='-NoLogo -NoProfile -File "'+$script+'" -RunId '+$id
if($ReadOnlyPilot){$arguments+=' -ReadOnlyPilot'}
if($BackupBoot0){$arguments+=' -BackupBoot0'}
if($BackupSmallPartitions){$arguments+=' -BackupSmallPartitions'}
if($ProbeSecureStorage){$arguments+=' -ProbeSecureStorage'}
if($BackupSys){$arguments+=' -BackupSys -SysMaxNewChunks '+$SysMaxNewChunks}
if($ProbeNand){$arguments+=' -ProbeNand'}
if($HttpOnly){$arguments+=' -HttpOnly'}
if(-not $DryRun){
 $arguments+=' -Execute'
 if($ReportDirectory){$arguments+=' -ReportDirectory "'+$ReportDirectory+'"'}
}
$stdout=Join-Path $root ("wifi-cycle-$id-stdout.log")
$stderr=Join-Path $root ("wifi-cycle-$id-stderr.log")
$proc=Start-Process -FilePath $pwsh -ArgumentList $arguments -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
Write-Host "Started independent Windows Carlinkit cycle: $id, PID $($proc.Id)."
Write-Host "Mode: $(if($DryRun){'dry-run'}else{'live'})"
Write-Host "Progress log: $(Join-Path $root "wifi-cycle-$id.log")"
Write-Host "Results stay on this laptop. The original Wi-Fi is automatically restored."
