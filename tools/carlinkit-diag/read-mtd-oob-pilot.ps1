# V851SE private read-only MTD ioctl/OOB pilot. No flash writes.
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
 # Include adjacent pages and another partition to distinguish an unsupported
 # ioctl from a bad argument or region-specific NAND controller behaviour.
 foreach($entry in @('3:0','3:1','3:64','1:0','0:1')){
  $parts=$entry.Split(':')
  $part=[int]$parts[0]
  $page=[int]$parts[1]
  $dev='/dev/mtd'+$part+'ro'
  $remoteOob='/tmp/v851se-oob-mtd'+$part+'-p'+$page+'-'+$stamp+'.bin'
  $remoteFiles+=$remoteOob
  $r=Invoke-Adb @('-s',$Device,'shell',$remote,'--oob',$dev,"$page",$remoteOob) 12000
  $record=[ordered]@{partition=$part;page=$page;status=$r.status;stdout=$r.stdout;stderr=$r.stderr}
  # Vendor adbd reports shell exit 0 even when the command exited nonzero.
  # Require an explicit successful read marker, never assume exit status.
  if($r.status -eq 0 -and $r.stdout -match 'oob_read=ok\s+page='){
   $local=Join-Path $OutputDirectory ('v851se-mtd'+$part+'-page'+$page+'-oob-'+$stamp+'.bin')
   $pulled=$false
   for($attempt=1;$attempt -le 4;$attempt++){
    $x=Invoke-Adb @('-s',$Device,'pull',$remoteOob,$local) 12000
    if($x.status -eq 0 -and (Test-Path -LiteralPath $local) -and (Get-Item -LiteralPath $local).Length -eq 128){
     $record.sha256=(Get-FileHash -LiteralPath $local -Algorithm SHA256).Hash.ToLowerInvariant()
     $record.bytes=128
     $record.localFile=$local
     $pulled=$true
     break
    }
   }
   if(-not $pulled){
    # Vendor adbd rejects binary sync/pull sometimes. Hex text is safe over
    # its PTY-only shell, unlike streaming raw bytes through that PTY.
    $dump=Invoke-Adb @('-s',$Device,'shell','hexdump','-v','-C',$remoteOob) 8000
    if($dump.status -ne 0){
     $record.status='binary-and-text-transfer-failed'
     $record.transferError=$dump.stderr
    }else{
     $bytes=[System.Collections.Generic.List[byte]]::new()
     foreach($line in ($dump.stdout -split '[\r\n]+')){
      if($line -notmatch '^[0-9a-fA-F]{8}\s+'){continue}
      $lhs=($line -split '\|',2)[0]
      if($lhs.Length -le 8){continue}
      foreach($match in [regex]::Matches($lhs.Substring(8),'(?i)\b[0-9a-f]{2}\b')){
       $bytes.Add([Convert]::ToByte($match.Value,16))
      }
     }
     if($bytes.Count -ne 128){
      $record.status='hex-transfer-wrong-byte-count'
      $record.hexDecodedBytes=$bytes.Count
     }else{
      [System.IO.File]::WriteAllBytes($local,$bytes.ToArray())
      $record.sha256=(Get-FileHash -LiteralPath $local -Algorithm SHA256).Hash.ToLowerInvariant()
      $record.bytes=128
      $record.localFile=$local
      $record.transfer='canonical-hex-over-pty'
      $record.status=0
      $pulled=$true
     }
    }
   }
  }
  if($r.status -eq 0 -and $r.stdout -notmatch 'oob_read=ok\s+page='){
   $record.status='remote-command-failed-or-unsupported'
  }
  $report.oob+=$record
 }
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
