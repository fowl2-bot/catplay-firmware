# V851SE private read-only MTD geometry/badblock probe. OOB reads disabled after kernel/ABI error.
param([Parameter(Mandatory)][string]$AdbExe,[Parameter(Mandatory)][string]$Device,[Parameter(Mandatory)][string]$OutputDirectory,[string]$ProbeExe=(Join-Path $env:TEMP 'v851se-mtd-ro-probe.armhf'))
$ErrorActionPreference='Stop'
$remote='/tmp/v851se-mtd-ro-probe'
$stamp=[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
$report=[ordered]@{tool='v851se-mtd-oob-pilot';timeUTC=[DateTime]::UtcNow.ToString('o');status='starting';probe=@{};badblocks=@{};oob=@();cleanup=@{}}
function Invoke-Adb([string[]]$words,[int]$timeout=10000) {
 $p=[System.Diagnostics.Process]::new()
 $p.StartInfo.FileName=$AdbExe
 $p.StartInfo.UseShellExecute=$false
 $p.StartInfo.CreateNoWindow=$true
 $p.StartInfo.RedirectStandardOutput=$true
 $p.StartInfo.RedirectStandardError=$true
 foreach($w in $words){$p.StartInfo.ArgumentList.Add($w)}
 try{
  $null=$p.Start()
  if(-not $p.WaitForExit($timeout)){
   $p.Kill($true)
   return @{status='timeout';stdout='';stderr=''}
  }
  return @{status=$p.ExitCode;stdout=$p.StandardOutput.ReadToEnd().Trim();stderr=$p.StandardError.ReadToEnd().Trim()}
 }catch{return @{status='exception';stderr=$_.Exception.Message;stdout=''}}
 finally{$p.Dispose()}
}
function Require-Success($result,[string]$description) {
 if($result.status -ne 0){throw ("{0}: status={1} stderr={2}" -f $description,$result.status,$result.stderr)}
}
$remoteFiles=@()
try {
 if(-not(Test-Path -LiteralPath $ProbeExe -PathType Leaf)){throw "Missing ARM probe binary"}
 if(-not(Test-Path -LiteralPath $AdbExe -PathType Leaf)){throw "Missing adb.exe"}
 $report.binarySha256=(Get-FileHash -LiteralPath $ProbeExe -Algorithm SHA256).Hash.ToLowerInvariant()
 if($report.binarySha256 -ne 'c96c6101856687f6b4a65158eeed236b7892ff1435fcca72f43432251d25f5c9'){throw "Wrong ARM probe binary hash"}
 $tmpfsConfirmed=$false
 for($i=1;$i -le 5;$i++){
  $mount=Invoke-Adb @('-s',$Device,'shell','cat','/proc/mounts')
  if($mount.status -eq 0 -and $mount.stdout -match '(?m)^tmpfs\s+/tmp\s+tmpfs\s'){$tmpfsConfirmed=$true;break}
 }
 if(-not $tmpfsConfirmed){throw 'Refusing: /tmp not confirmed as tmpfs after five read-only probes'}
 Require-Success (Invoke-Adb @('-s',$Device,'push',$ProbeExe,$remote) 15000) 'RAM binary staging'
 Require-Success (Invoke-Adb @('-s',$Device,'shell','chmod','700',$remote)) 'chmod RAM binary'
 Require-Success (Invoke-Adb @('-s',$Device,'shell',$remote,'--selftest')) 'ARM binary selftest'
 foreach($part in 0,1,2,3){
  $dev='/dev/mtd'+$part+'ro'
  $r=Invoke-Adb @('-s',$Device,'shell',$remote,'--info',$dev) 8000
  $report.probe['mtd'+$part]=$r
  Require-Success $r ('mtd'+$part+' geometry')
 }
 foreach($part in 0,1,2,3){
  $dev='/dev/mtd'+$part+'ro'
  $report.badblocks['mtd'+$part]=Invoke-Adb @('-s',$Device,'shell',$remote,'--badblocks',$dev) 12000
 }
 $null=New-Item -ItemType Directory -Path $OutputDirectory -Force
 # OOB reads intentionally disabled. The stock kernel returned EINVAL for
 # MTD3 and subsequently reported a segmentation fault; repeated shell
 # attempts timed out. A separate HTTP-only check confirmed port 80 alive.
 # Retain this safe geometry/badblock-only diagnostic until driver review.
 $report.oob=@(@{status='disabled-after-mtd3-einval-and-segfault';reason='Requires separate reviewed reader and explicit opt-in'})
 $report.status='complete'
}catch{
 $report.status='error'
 $report.error=$_.Exception.Message
}finally{
 foreach($file in $remoteFiles){$report.cleanup[$file]=(Invoke-Adb @('-s',$Device,'shell','rm','-f',$file) 4000).status}
 $report.cleanup.binary=(Invoke-Adb @('-s',$Device,'shell','rm','-f',$remote) 4000).status
 $report|ConvertTo-Json -Depth 7 -Compress
}
if($report.status -ne 'complete'){exit 2}
