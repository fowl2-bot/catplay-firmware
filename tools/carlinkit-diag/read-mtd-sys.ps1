# Resumable, read-only V851SE sys /dev/mtd3ro capture.
# 256 KiB NAND-erase-aligned chunks, host-side SHA256 checkpoints.
# Outputs ECC-corrected logical bytes; does NOT preserve OOB/bad-block map
# or provide an atomic snapshot of the mounted live UBI filesystem.
param(
 [switch]$SelfTest,
 [string]$AdbExe,
 [string]$Device,
 [string]$OutputDirectory,
 [ValidateRange(10,125)][int]$BudgetSeconds=90,
 [ValidateRange(1,492)][int]$MaxNewChunks=492
)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest

$SizeBytes=0x07b00000
$ChunkBytes=0x40000
$PageBytes=4096
$PagesPerChunk=64
$ChunkCount=492
$Source='/dev/mtd3ro'

function Get-Hash([string]$Path) {
 return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Test-Chunk([string]$File) {
 $hashfile="$File.sha256"
 if(-not(Test-Path -LiteralPath $File -PathType Leaf) -or -not(Test-Path -LiteralPath $hashfile -PathType Leaf)){return $false}
 if((Get-Item -LiteralPath $File).Length -ne $ChunkBytes){return $false}
 $saved=(Get-Content -LiteralPath $hashfile -Raw).Trim()
 if($saved -notmatch '^[0-9a-f]{64}$'){return $false}
 return ((Get-Hash $File) -eq $saved)
}
function Invoke-AdbChecked {
 param([string]$Arguments,[string]$Stage,[int]$TimeoutMs=16000)
 $p=[System.Diagnostics.Process]::new()
 $p.StartInfo.FileName=$AdbExe
 $p.StartInfo.Arguments=$Arguments
 $p.StartInfo.UseShellExecute=$false
 $p.StartInfo.CreateNoWindow=$true
 $p.StartInfo.RedirectStandardOutput=$true
 $p.StartInfo.RedirectStandardError=$true
 $started=$false
 try{
  [void]$p.Start()
  $started=$true
  $out=$p.StandardOutput.ReadToEndAsync()
  $err=$p.StandardError.ReadToEndAsync()
  if(-not $p.WaitForExit($TimeoutMs)){
   try{$p.Kill($true)}catch{}
   throw "ADB $Stage timeout"
  }
  $outText=$out.GetAwaiter().GetResult()
  $errText=$err.GetAwaiter().GetResult()
  if($p.ExitCode -ne 0){throw "ADB $Stage failed ($($p.ExitCode)): $errText $outText"}
  return $outText
 }finally{
  if($started -and -not $p.HasExited){try{$p.Kill($true)}catch{}}
  $p.Dispose()
 }
}
function Write-JsonAtomic([object]$Value,[string]$Path) {
 $temp="$Path.new"
 $Value | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $temp -Encoding utf8
 Move-Item -LiteralPath $temp -Destination $Path -Force
}

if($SelfTest){
 if($ChunkCount -ne 492 -or $PagesPerChunk -ne 64 -or $SizeBytes -ne 128974848){throw 'Bad MTD geometry'}
 $dir=Join-Path $env:TEMP ('v851se-backup-test-'+[guid]::NewGuid().ToString('N'))
 try{
  $null=New-Item -ItemType Directory -Path $dir -Force
  $test=Join-Path $dir '0000.bin'
  [System.IO.File]::WriteAllBytes($test,[byte[]]::new($ChunkBytes))
  (Get-Hash $test)|Set-Content -LiteralPath "$test.sha256" -Encoding ascii
  if(-not(Test-Chunk $test)){throw 'Valid chunk rejected'}
  [System.IO.File]::WriteAllBytes($test,[byte[]]::new(64))
  if(Test-Chunk $test){throw 'Short chunk accepted'}
  [System.IO.File]::WriteAllBytes($test,[byte[]]::new($ChunkBytes))
  $bytes=[System.IO.File]::ReadAllBytes($test);$bytes[42]=1
  [System.IO.File]::WriteAllBytes($test,$bytes)
  if(Test-Chunk $test){throw 'Corrupted chunk accepted'}
  Write-Host 'Resumable sys-backup corruption checks: PASS'
 }finally{if(Test-Path -LiteralPath $dir){Remove-Item -LiteralPath $dir -Recurse -Force}}
 exit 0
}

if(-not $AdbExe -or -not $Device -or -not $OutputDirectory){throw 'AdbExe, Device and OutputDirectory required'}
if(-not(Test-Path -LiteralPath $AdbExe -PathType Leaf)){throw 'ADB executable not found'}
$root=Join-Path $OutputDirectory 'sys-readonly'
$null=New-Item -ItemType Directory -Path $root -Force
$lockStream=$null
try{
 $lockStream=[System.IO.File]::Open((Join-Path $root 'capture.lock'),[System.IO.FileMode]::OpenOrCreate,[System.IO.FileAccess]::ReadWrite,[System.IO.FileShare]::None)
 $deadline=[DateTime]::UtcNow.AddSeconds($BudgetSeconds)
 $new=0
 foreach($pass in 1..2){
  $passDir=Join-Path $root ("pass-$pass")
  $null=New-Item -ItemType Directory -Path $passDir -Force
  for($i=0;$i -lt $ChunkCount;$i++){
   $file=Join-Path $passDir ('{0:d4}.bin' -f $i)
   if(Test-Chunk $file){continue}
   if(Test-Path -LiteralPath $file -PathType Leaf){throw "Existing chunk $pass/$i fails hash verification. Preserve it for inspection."}
   if([DateTime]::UtcNow -ge $deadline -or $new -ge $MaxNewChunks){break}
   $remote="/tmp/catplay-sys-"+[guid]::NewGuid().ToString('N').Substring(0,10)+'.bin'
   $part="$file.partial"
   $skip=$i*$PagesPerChunk
   try{
    $null=Invoke-AdbChecked -Stage "read sys pass $pass chunk $i" -Arguments "-s $Device shell dd if=$Source of=$remote bs=$PageBytes skip=$skip count=$PagesPerChunk"
    # Old stock adbd intermittently closes sync pulls; retry transfers
    # from the same RAM file. Never ignore a read/length/hash error.
    $pulled=$false
    for($attempt=1;$attempt -le 4;$attempt++){
     if(Test-Path -LiteralPath $part){Remove-Item -LiteralPath $part -Force}
     try{
      $null=Invoke-AdbChecked -Stage "pull sys pass $pass chunk $i attempt $attempt" -Arguments ('-s {0} pull {1} "{2}"' -f $Device,$remote,$part)
      $pulled=$true
      break
     }catch{
      if($attempt -eq 4){throw}
      Write-Host "ADB sync retry $attempt for pass $pass chunk $i"
      Start-Sleep -Milliseconds 350
     }
    }
    if(-not $pulled -or -not(Test-Path -LiteralPath $part -PathType Leaf)){throw 'ADB sync returned no chunk'}
    $size=(Get-Item -LiteralPath $part).Length
    if($size -ne $ChunkBytes){throw "Short chunk $pass/$i ($size bytes)"}
    $sha=Get-Hash $part
    Move-Item -LiteralPath $part -Destination $file
    $sha|Set-Content -LiteralPath "$file.sha256.new" -Encoding ascii
    Move-Item -LiteralPath "$file.sha256.new" -Destination "$file.sha256"
    $new++
    if($new -eq 1 -or $new%10 -eq 0){Write-Host "sys pass ${pass}: $new new chunks, latest $i/$($ChunkCount-1)"}
   }finally{
    try{
     $null=Invoke-AdbChecked -Stage 'delete remote RAM chunk' -TimeoutMs 5000 -Arguments "-s $Device shell rm -f $remote"
    }catch{throw 'Cannot confirm remote RAM chunk deletion'}
    if(Test-Path -LiteralPath $part){Remove-Item -LiteralPath $part -Force}
   }
  }
  $complete=$true
  for($j=0;$j -lt $ChunkCount;$j++){
   if(-not(Test-Chunk (Join-Path $passDir ('{0:d4}.bin' -f $j)))){$complete=$false;break}
  }
  if(-not $complete){break}
 }
 $counts=@{}
 foreach($pass in 1..2){
  $passDir=Join-Path $root ("pass-$pass")
  $count=0
  for($j=0;$j -lt $ChunkCount;$j++){
   if(Test-Chunk (Join-Path $passDir ('{0:d4}.bin' -f $j))){$count++}
  }
  $counts["pass$pass"]=$count
 }
 $different=0
 if($counts.pass1 -eq $ChunkCount -and $counts.pass2 -eq $ChunkCount){
  for($j=0;$j -lt $ChunkCount;$j++){
   $name='{0:d4}.bin.sha256' -f $j
   $a=(Get-Content -LiteralPath (Join-Path $root "pass-1/$name") -Raw).Trim()
   $b=(Get-Content -LiteralPath (Join-Path $root "pass-2/$name") -Raw).Trim()
   if($a -ne $b){$different++}
  }
 }
 $status=if($counts.pass1 -lt $ChunkCount){'partial-first-pass'}elseif($counts.pass2 -lt $ChunkCount){'partial-second-pass'}elseif($different){'changed-live-ubi'}else{'two-passes-match'}
 $summary=[ordered]@{
  source=$Source;totalBytes=$SizeBytes;chunkBytes=$ChunkBytes;totalChunks=$ChunkCount
  pass1Chunks=$counts.pass1;pass2Chunks=$counts.pass2;newChunksThisRun=$new
  differentChunks=$different;status=$status;updatedUTC=[DateTime]::UtcNow.ToString('o')
  caveat='ECC-corrected MTD data only; live UBI not an atomic snapshot; no OOB/bad-block map; not restore-grade'
 }
 Write-JsonAtomic -Value $summary -Path (Join-Path $root 'status.json')
 [pscustomobject]$summary|ConvertTo-Json -Compress
}finally{
 if($lockStream){$lockStream.Dispose()}
}
