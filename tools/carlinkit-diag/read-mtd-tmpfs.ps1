# Bounded, read-only MTD backup using tmpfs staging and ADB's binary-safe sync.
# Intended for the stock V851SE's legacy PTY-only ADB daemon.
param(
 [switch]$SelfTest,
 [string]$AdbExe,
 [string]$Device,
 [string]$OutputDirectory,
 [ValidateSet('boot0','uboot','secure_storage')][string]$Partition='boot0'
)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest

# Exact, read-only stock MTD partition sizes observed on the V851SE.
$Layout=@{
 boot0=@{mtd='mtd0ro';size=1048576}
 uboot=@{mtd='mtd1ro';size=3145728}
 secure_storage=@{mtd='mtd2ro';size=1048576}
}
$Mtd=$Layout[$Partition].mtd
$ExpectedBytes=$Layout[$Partition].size
$ChunkBytes=262144
$PagesPerChunk=$ChunkBytes/4096

function Invoke-AdbChecked {
 param([string]$Arguments,[string]$Stage='unspecified',[int]$TimeoutMs=20000)
 $p=[System.Diagnostics.Process]::new()
 $p.StartInfo.FileName=$AdbExe
 $p.StartInfo.UseShellExecute=$false
 $p.StartInfo.CreateNoWindow=$true
 $p.StartInfo.RedirectStandardOutput=$true
 $p.StartInfo.RedirectStandardError=$true
 $p.StartInfo.Arguments=$Arguments
 $started=$false
 try{
  [void]$p.Start()
  $started=$true
  $out=$p.StandardOutput.ReadToEndAsync()
  $err=$p.StandardError.ReadToEndAsync()
  if(-not $p.WaitForExit($TimeoutMs)){
   try{$p.Kill($true)}catch{}
   throw 'ADB command timeout'
  }
  $outText=$out.GetAwaiter().GetResult()
  $errText=$err.GetAwaiter().GetResult()
  if($p.ExitCode -ne 0){throw "ADB $Stage returned $($p.ExitCode): $errText $outText"}
  return $outText
 }finally{
  if($started -and -not $p.HasExited){try{$p.Kill($true)}catch{}}
  $p.Dispose()
 }
}

if($SelfTest){
 if($ExpectedBytes -ne $Layout[$Partition].size -or $ChunkBytes -ne 262144 -or ($ChunkBytes % 4096) -ne 0){
  throw 'Unsafe test geometry'
 }
 Write-Host 'Read-only backup geometry self-test: PASS'
 exit 0
}
if(-not $AdbExe -or -not $Device -or -not $OutputDirectory){
 throw 'AdbExe, Device and OutputDirectory are required'
}
if(-not (Test-Path -LiteralPath $AdbExe -PathType Leaf)){throw 'ADB executable missing'}
$null=New-Item -ItemType Directory -Path $OutputDirectory -Force
$stamp=[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
$nonce=[guid]::NewGuid().ToString('N').Substring(0,8)
$target=Join-Path $OutputDirectory "v851se-$Partition-$stamp-$nonce.bin"
$partials=@("$target.first.partial","$target.second.partial")
$manifest="$target.manifest.json"
$verified=$false
$digests=@()
$deadline=[DateTime]::UtcNow.AddSeconds(135)
try{
 foreach($pass in 0..1){
  $partial=$partials[$pass]
  $stream=[System.IO.File]::Open($partial,[System.IO.FileMode]::CreateNew,
    [System.IO.FileAccess]::Write,[System.IO.FileShare]::None)
  try{
   for($index=0;$index -lt ($ExpectedBytes/$ChunkBytes);$index++){
    if([DateTime]::UtcNow -gt $deadline){throw 'Backup deadline exceeded'}
    $skip=$index*$PagesPerChunk
    $remote="/tmp/catplay-readonly-$stamp-$nonce-$pass-$index.bin"
    $chunk=Join-Path $OutputDirectory "v851se-$stamp-$nonce-$pass-$index.chunk.partial"
    try{
     # Only the read-only MTD char device is opened. The output is temporary
     # RAM-backed /tmp (verified separately from /proc/mounts).
     $null=Invoke-AdbChecked -Stage "read $Mtd page $skip" -Arguments "-s $Device shell dd if=/dev/$Mtd of=$remote bs=4096 skip=$skip count=$PagesPerChunk"
     $null=Invoke-AdbChecked -Stage "pull $Mtd page $skip" -Arguments ('-s {0} pull {1} "{2}"' -f $Device,$remote,$chunk)
     if(-not (Test-Path -LiteralPath $chunk -PathType Leaf)){throw 'Missing ADB sync chunk'}
     $length=(Get-Item -LiteralPath $chunk).Length
     if($length -ne $ChunkBytes){throw "Unexpected binary chunk length: $length"}
     $src=[System.IO.File]::OpenRead($chunk)
     try{$src.CopyTo($stream)}finally{$src.Dispose()}
    }finally{
     # Must clean remote tmpfs regardless of pull/checksum outcome.
     try{
      $null=Invoke-AdbChecked -Arguments "-s $Device shell rm -f $remote"
     }catch{Write-Warning 'Could not confirm remote temporary file cleanup';throw}
     if(Test-Path -LiteralPath $chunk){Remove-Item -LiteralPath $chunk -Force}
    }
   }
   $stream.Flush()
  }finally{$stream.Dispose()}
  $size=(Get-Item -LiteralPath $partial).Length
  if($size -ne $ExpectedBytes){throw "Unexpected backup size: $size"}
  $sha=(Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash.ToLowerInvariant()
  $digests+= $sha
  Write-Host "Verified read-only pass $($pass+1): $size bytes"
 }
 if($digests[0] -ne $digests[1]){throw 'Two independent NAND reads produced different SHA256 hashes'}
 Move-Item -LiteralPath $partials[0] -Destination $target
 Remove-Item -LiteralPath $partials[1] -Force
 $record=[ordered]@{
  source="/dev/$Mtd";bytes=$ExpectedBytes;sha256=$digests[0]
  capturedUTC=$stamp;twoIndependentReadsMatch=$true
  method='MTD read-only character device -> tmpfs 256KiB chunks -> ADB sync pull'
  limitations='ECC-corrected data only; no OOB or bad-block map; NOT a restore-grade NAND backup'
 }
 $record|ConvertTo-Json -Depth 3|Set-Content -LiteralPath $manifest -Encoding utf8
 $verified=$true
 [pscustomobject]@{status='ok';bytes=$ExpectedBytes;sha256=$digests[0];
  localFile=$target;twoIndependentReadsMatch=$true}|ConvertTo-Json -Compress
}finally{
 if(-not $verified){
  foreach($p in $partials){
   if(Test-Path -LiteralPath $p){Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue}
  }
 }
}
