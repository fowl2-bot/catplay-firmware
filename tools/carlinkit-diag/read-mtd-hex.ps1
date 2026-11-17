# Read-only, text-safe backup for PTY-only stock ADB on the V851SE.
# Use only after temporary ADB is connected; never writes to NAND.
param(
 [switch]$SelfTest,
 [string]$AdbExe,
 [string]$Device,
 [ValidateSet('mtd0ro')][string]$Mtd='mtd0ro',
 [int]$ExpectedBytes=1048576,
 [int]$ChunkBytes=65536,
 [string]$OutputDirectory
)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest

function ConvertFrom-CanonicalHexdump {
 param([string]$Text,[int]$Expected)
 # All contents must be canonical -C rows; a PTY may double carriage returns.
 $lines=$Text.Replace("`r","").Split([char]10)
 $hex=[System.Text.StringBuilder]::new([Math]::Max(0,$Expected*2))
 $offset=0
 $footer=$null
 foreach($raw in $lines) {
  $line=$raw.Trim()
  if(-not $line){continue}
  if($line -match '^[0-9a-fA-F]{8}$') {
   if($null -ne $footer){throw 'Duplicate hexdump end marker'}
   $footer=[Convert]::ToInt64($line,16)
   continue
  }
  if($null -ne $footer){throw 'Unexpected data after hexdump end marker'}
  $bar=$line.IndexOf('|')
  if($bar -lt 0){throw 'Unexpected text or collapsed hexdump row'}
  $prefix=$line.Substring(0,$bar).Trim()
  $words=[regex]::Split($prefix,'\s+')
  if($words.Count -lt 2 -or $words[0] -notmatch '^[0-9a-fA-F]{8}$'){
   throw 'Malformed hexdump row header'
  }
  $rowOffset=[Convert]::ToInt64($words[0],16)
  if($rowOffset -ne $offset){throw "Noncontiguous hexdump offset (at $offset)"}
  if($words.Count -gt 17){throw 'More than 16 bytes in one row'}
  for($i=1;$i -lt $words.Count;$i++){
   $word=$words[$i]
   if($word -notmatch '^[0-9a-fA-F]{2}$'){throw 'Malformed hex byte'}
   [void]$hex.Append($word)
   $offset++
  }
  if($offset -gt $Expected){throw 'Received more than the requested byte count'}
 }
 if($null -eq $footer -or $footer -ne $Expected -or $offset -ne $Expected){
  throw "Incomplete hexdump: received $offset, footer $footer, expected $Expected"
 }
 return ,([Convert]::FromHexString($hex.ToString()))
}

function Read-HexChunk {
 param([int]$SkipPages,[int]$CountPages)
 $expected=$CountPages*4096
 $remote="dd if=/dev/$Mtd bs=4096 skip=$SkipPages count=$CountPages 2>/dev/null | hexdump -v -C"
 $proc=[System.Diagnostics.Process]::new()
 $proc.StartInfo.FileName=$AdbExe
 $proc.StartInfo.UseShellExecute=$false
 $proc.StartInfo.CreateNoWindow=$true
 $proc.StartInfo.RedirectStandardOutput=$true
 $proc.StartInfo.RedirectStandardError=$true
 foreach($arg in @('-s',$Device,'shell',$remote)){
  [void]$proc.StartInfo.ArgumentList.Add($arg)
 }
 try {
  [void]$proc.Start()
  # Consume both pipes concurrently to avoid a Windows stdout pipe deadlock.
  $stdout=$proc.StandardOutput.ReadToEndAsync()
  $stderr=$proc.StandardError.ReadToEndAsync()
  if(-not $proc.WaitForExit(30000)){
   try{$proc.Kill($true)}catch{}
   throw 'ADB chunk timed out'
  }
  $out=$stdout.GetAwaiter().GetResult()
  $err=$stderr.GetAwaiter().GetResult()
  if($proc.ExitCode -ne 0){throw "ADB failed with exit $($proc.ExitCode): $err"}
  return ,(ConvertFrom-CanonicalHexdump -Text $out -Expected $expected)
 }finally{
  if(-not $proc.HasExited){try{$proc.Kill($true)}catch{}}
  $proc.Dispose()
 }
}

if($SelfTest){
 $data = 0..31 | ForEach-Object { '{0:x2}' -f $_ }
 $lines=@(
   ('00000000  '+(($data[0..7] -join ' ')+'  '+($data[8..15] -join ' '))+'  |................|'),
   ('00000010  '+(($data[16..23] -join ' ')+'  '+($data[24..31] -join ' '))+'  |................|'),
   '00000020'
 )
 $sample=$lines -join "`r`r`n"
 $bytes=ConvertFrom-CanonicalHexdump -Text $sample -Expected 32
 if($bytes.Count -ne 32 -or $bytes[0] -ne 0 -or $bytes[31] -ne 31){
  throw 'Valid hexdump test failed'
 }
 $bad=$sample.Replace('00000010','00000020')
 $rejected=$false
 try{$null=ConvertFrom-CanonicalHexdump -Text $bad -Expected 32}catch{$rejected=$true}
 if(-not $rejected){throw 'Malformed offset was accepted'}
 Write-Host 'Hexdump decoder self-tests: PASS'
 exit 0
}

if(-not $AdbExe -or -not $Device -or -not $OutputDirectory){
 throw 'AdbExe, Device and OutputDirectory are required'
}
if($ExpectedBytes -ne 1048576 -or $ChunkBytes -ne 65536){
 throw 'First-stage pilot allows exactly 1 MiB boot0, in 64 KiB chunks'
}
if(-not (Test-Path -LiteralPath $AdbExe -PathType Leaf)){throw 'ADB executable not found'}
$null=New-Item -ItemType Directory -Path $OutputDirectory -Force
$stamp=[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
$destination=Join-Path $OutputDirectory "v851se-boot0-$stamp.bin"
$partial1="$destination.read1.partial"
$partial2="$destination.read2.partial"
$verified=$false
$begin=[DateTime]::UtcNow
try {
 $digests=@()
 foreach($pass in 1..2){
  $target=if($pass -eq 1){$partial1}else{$partial2}
  $stream=[System.IO.File]::Open($target,[System.IO.FileMode]::CreateNew,
    [System.IO.FileAccess]::Write,[System.IO.FileShare]::None)
  try {
   for($page=0;$page -lt ($ExpectedBytes/4096);$page+=($ChunkBytes/4096)){
    if(([DateTime]::UtcNow-$begin).TotalSeconds -gt 145){
     throw 'Backup deadline reached before Wi-Fi watchdog'
    }
    $data=Read-HexChunk -SkipPages $page -CountPages ($ChunkBytes/4096)
    if($data.Length -ne $ChunkBytes){throw 'Short decoded chunk'}
    $stream.Write($data,0,$data.Length)
   }
   $stream.Flush()
  }finally{$stream.Dispose()}
  $length=(Get-Item -LiteralPath $target).Length
  if($length -ne $ExpectedBytes){throw "Read $pass length mismatch: $length"}
  $digest=(Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
  $digests+= $digest
  Write-Host "Read-only pass ${pass}: $length bytes SHA256 $digest"
 }
 if($digests[0] -ne $digests[1]){throw 'Independent backup passes have different SHA256 hashes'}
 Move-Item -LiteralPath $partial1 -Destination $destination
 Remove-Item -LiteralPath $partial2 -Force
 $manifest=[ordered]@{
   source='/dev/mtd0ro';type='ECC-corrected data only; no OOB/bad-block metadata'
   capturedUTC=$stamp;bytes=$ExpectedBytes;sha256=$digests[0]
   method='PTY-safe hexdump -v -C, 64KiB chunks, two independent reads'
   verifiedSecondRead=$true
 }
 $manifest|ConvertTo-Json -Depth 3|Set-Content -LiteralPath "$destination.manifest.json" -Encoding utf8
 $verified=$true
 [pscustomobject]@{status='ok';bytes=$ExpectedBytes;sha256=$digests[0];localFile=$destination;verifiedSecondRead=$true}|ConvertTo-Json -Compress
}finally{
 if(-not $verified){
  foreach($path in @($partial1,$partial2)){
   if(Test-Path -LiteralPath $path){Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue}
  }
 }
}
