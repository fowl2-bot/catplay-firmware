# One-shot, opt-in ADB test on user's own V851SE. No firmware writes or persistent changes.
param([switch]$StartAdb,[switch]$NoPrompt,[switch]$UsbOnly,[switch]$ReadOnlyPilot,[switch]$BackupBoot0,[switch]$BackupSmallPartitions,[switch]$ProbeSecureStorage ,[switch]$BackupSys,[switch]$ProbeNand,[ValidateRange(1,492)][int]$SysMaxNewChunks=492)
$ErrorActionPreference='Stop'
$ip='192.168.50.100';$device=$ip+':5555'
$adb=Join-Path $env:TEMP 'carlinkit-platform-tools\platform-tools\adb.exe'
$dir=Join-Path $env:TEMP 'carlinkit-diag-reports'
$null=New-Item -ItemType Directory -Path $dir -Force
$path=Join-Path $dir ('v851se-adb-'+[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')+'.json')
$report=[ordered]@{tool='carlinkit-wifi-adb-v3';target=$ip;timeUTC=[DateTime]::UtcNow.ToString('o');initial=@{};start=$null;after=$null;adb=@{};cleanup=@{}}
function Port([int]$port) {
 $c=New-Object System.Net.Sockets.TcpClient
 try {
  $a=$c.BeginConnect($ip,$port,$null,$null)
  if(-not $a.AsyncWaitHandle.WaitOne(800)){return 'timeout'}
  try{$c.EndConnect($a);return 'open'}catch{return 'closed'}
 }catch{return 'error'}finally{$c.Close()}
}
function Cgi([string]$action) {
 if($action -eq 'start'){$uri="http://$ip/cgi-bin/submition.cgi?filename=a;adbd&"}
 elseif($action -eq 'stop'){$uri=('http://{0}/cgi-bin/submition.cgi?filename=a;killall'+'$'+'{{IFS}}adbd&') -f $ip}
 else{throw 'Invalid CGI action'}
 $req=[System.Net.HttpWebRequest][System.Net.WebRequest]::Create($uri)
 $req.Method='POST';$req.Accept='true';$req.ContentType='application/x-www-form-urlencoded'
 $req.Proxy=$null;$req.AllowAutoRedirect=$false
 $req.Timeout=3500;$req.ReadWriteTimeout=3500;$req.ContentLength=1
 $res=$null
 try{
  $s=$req.GetRequestStream()
  try{$s.Write([byte[]](120),0,1)}finally{$s.Dispose()}
  $res=[System.Net.HttpWebResponse]$req.GetResponse()
  return "HTTP $([int]$res.StatusCode)"
 }catch{
  # A persistent CGI request may never return because it is waiting for adbd.
  # The subsequent TCP and ADB protocol checks, not the HTTP status, decide success.
  if($_.Exception.ToString() -match 'timed out|timeout'){
   return 'HTTP timeout (expected if spawned adbd keeps CGI busy; verify below)'
  }
  return "Request error: $($_.Exception.Message)"
 }
 finally{if($res){$res.Dispose()}}
}
function Adb([string]$arguments,[int]$timeout=4500){
 if(-not(Test-Path -LiteralPath $adb)){return @{status='no adb.exe'}}
 $p=New-Object System.Diagnostics.Process
 $p.StartInfo.FileName=$adb;$p.StartInfo.Arguments=$arguments
 $p.StartInfo.UseShellExecute=$false;$p.StartInfo.CreateNoWindow=$true
 $p.StartInfo.RedirectStandardOutput=$true;$p.StartInfo.RedirectStandardError=$true
 try{
  $null=$p.Start()
  if(-not $p.WaitForExit($timeout)){$p.Kill();return @{status='timeout'}}
  return @{status=$p.ExitCode;stdout=$p.StandardOutput.ReadToEnd().Trim();stderr=$p.StandardError.ReadToEnd().Trim()}
 }catch{return @{status='error';message=$_.Exception.Message}}
 finally{$p.Dispose()}
}
# This vendor's adbd only offers a PTY for "shell", which changes binary
# output. Instead create a 4 KiB file in VERIFIED tmpfs (/tmp), then use
# the working binary-safe ADB sync/pull transport. Delete remote RAM file.
# No NAND or other persistent writes, no factory identity partition reads.
function Read-Boot0Pilot {
 $stamp=[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
 $remote='/tmp/catplay-boot0-pilot-'+$stamp+'.bin'
 $dest=Join-Path $dir ('v851se-boot0-pilot-'+$stamp+'.bin')
 $result=@{status='not-started';bytes=0;remoteCleanup='not-attempted'}
 $success=$false
 try {
  $read=Adb "-s $device shell dd if=/dev/mtd0ro of=$remote bs=4096 count=1" 9000
  if($read.status -ne 0){
   $result.status='remote-read-error'
   $result.readStatus=$read.status
  } else {
   $pull=Adb ("-s {0} pull {1} `"{2}`"" -f $device,$remote,$dest) 9000
   if($pull.status -ne 0){
    $result.status='sync-pull-error'
    $result.pullStatus=$pull.status
   } elseif(-not(Test-Path -LiteralPath $dest)){
    $result.status='missing-host-file'
   } else {
    $result.bytes=(Get-Item -LiteralPath $dest).Length
    if($result.bytes -ne 4096){
     $result.status='short-or-corrupt'
    } else {
     $result.sha256=(Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash.ToLowerInvariant()
     $result.localFile=$dest
     $result.status='ok'
     $success=$true
    }
   }
  }
 }catch{
  $result.status='error'
  $result.detail=$_.Exception.Message
 }finally{
  # Cleanup is attempted even when read or sync failed.
  $cleanup=Adb "-s $device shell rm -f $remote" 4000
  $result.remoteCleanup=$cleanup.status
  if($cleanup.status -ne 0){
   Write-Warning 'Could not confirm deletion of temporary RAM pilot file'
  }
  if(-not $success -and (Test-Path -LiteralPath $dest)){
   Remove-Item -LiteralPath $dest -Force -ErrorAction SilentlyContinue
  }
 }
 return $result
}
# Send a minimal ADB CNXN packet, without authentication attempts or shell commands.
# AUTH or CNXN proves an ADB protocol peer is responding, not merely an open TCP port.
function Probe-AdbProtocol {
 $client=New-Object System.Net.Sockets.TcpClient
 try {
  $pending=$client.BeginConnect($ip,5555,$null,$null)
  if(-not $pending.AsyncWaitHandle.WaitOne(1250)){return @{status='connect-timeout'}}
  $client.EndConnect($pending)
  $stream=$client.GetStream()
  $stream.ReadTimeout=1800;$stream.WriteTimeout=1200
  $payload=[System.Text.Encoding]::ASCII.GetBytes("host::"+[char]0)
  $header=New-Object byte[] 24
  $values=@(
   [uint32]0x4e584e43, # CNXN
   [uint32]0x01000001, # ADB version
   [uint32]4096,
   [uint32]$payload.Length,
   [uint32](($payload | Measure-Object -Sum).Sum),
   [uint32]2980557244  # CNXN XOR 0xffffffff; decimal avoids WinPS signed hex conversion
  )
  for($i=0;$i -lt $values.Count;$i++){
   [System.Buffer]::BlockCopy([BitConverter]::GetBytes($values[$i]),0,$header,$i*4,4)
  }
  $stream.Write($header,0,$header.Length)
  $stream.Write($payload,0,$payload.Length)
  $reply=New-Object byte[] 24
  $n=0
  while($n -lt $reply.Length){
   $got=$stream.Read($reply,$n,$reply.Length-$n)
   if($got -eq 0){return @{status='disconnected';bytes=$n}}
   $n+=$got
  }
  $command=[System.Text.Encoding]::ASCII.GetString($reply,0,4)
  if($command -in @('AUTH','CNXN')){
   return @{status='adb-response';command=$command}
  }
  return @{status='unexpected-response';command=$command;headerHex=[BitConverter]::ToString($reply)}
 }catch{return @{status='error-or-timeout';detail=$_.Exception.Message}}
 finally {$client.Close()}
}
try{
 if($UsbOnly -and ($ReadOnlyPilot -or $BackupBoot0 -or $BackupSmallPartitions -or $ProbeSecureStorage -or $BackupSys -or $ProbeNand)){throw 'USB-only Stage 1 cannot read storage or run backup probes'}
 if($StartAdb){
  # Initialise the laptop's ADB server while still online, before changing Wi-Fi.
  # It listens on loopback port 5037; Windows firewall inbound access is unnecessary.
  $report.adb.hostPreflight=Adb 'start-server' 12000
  Write-Host "Local ADB server preflight: $($report.adb.hostPreflight.status)"
  if($report.adb.hostPreflight.status -ne 0){Write-Warning 'ADB server may not be ready; continue with protocol-only check.'}
 }
 if(-not $NoPrompt){Write-Host 'Connect Windows Wi-Fi to V851SE, then press Enter.';$null=Read-Host 'Ready'}
 $ips=@(Get-NetIPAddress -InterfaceAlias WiFi -AddressFamily IPv4 -ErrorAction SilentlyContinue|ForEach-Object IPAddress)
 $report.initial.wifiIPs=$ips
 if(-not @($ips|Where-Object{$_ -like '192.168.50.*'}).Count){throw 'Wrong Wi-Fi subnet; nothing sent.'}
 # Joining Wi-Fi and receiving DHCP may complete before the dongle HTTP service
 # becomes reachable. Poll a bounded period rather than requiring a second run.
 $report.initial.http='timeout'
 $report.initial.httpAttempts=0
 for($attempt=1;$attempt -le 24;$attempt++){
  $report.initial.http=Port 80
  $report.initial.httpAttempts=$attempt
  if($report.initial.http -eq 'open'){break}
  if($attempt -eq 1){Write-Host 'Waiting for dongle HTTP to become reachable (up to ~35 seconds)...'}
  Start-Sleep -Milliseconds 500
 }
 $report.initial.adb=Port 5555
 Write-Host "Before: HTTP=$($report.initial.http) ADB=$($report.initial.adb)"
 if($report.initial.http -ne 'open'){throw 'Management web interface not reachable'}
 if(-not $StartAdb){Write-Host 'Probe-only (no command); add -StartAdb to opt in.';return}
 if($report.initial.adb -eq 'open'){
  $report.start='skipped: already open';Write-Host 'ADB already listening; no CGI command.'
 }else{
  Write-Host 'One documented CGI command to start temporary adbd...'
  $report.start=Cgi 'start';Write-Host "CGI: $($report.start)"
 }
 for($n=0;$n -lt 12;$n++){$report.after=Port 5555;if($report.after -eq 'open'){break};Start-Sleep -Milliseconds 500}
 Write-Host "After: ADB=$($report.after)"
 if($report.after -ne 'open'){return}
 $report.adb.protocol=Probe-AdbProtocol
 Write-Host "ADB protocol: $($report.adb.protocol.status) $($report.adb.protocol.command)"
 if($report.adb.protocol.status -ne 'adb-response'){
  Write-Host 'Port is open but no valid ADB reply arrived. Skipping adb connect.'
  return
 }
 $report.adb.connect=Adb "connect $device" 9000
 Write-Host "ADB connect: $($report.adb.connect.stdout)"
 $report.adb.state=Adb "-s $device get-state" 3500
 if($report.adb.state.stdout -ne 'device'){Write-Host 'ADB unavailable or authorisation required.';return}
 Write-Host 'Collecting read-only Linux details...'
 $cmds=[ordered]@{
  identity='cat /proc/self/status';kernel='uname -a';cpu='cat /proc/cpuinfo';memory='cat /proc/meminfo'
  flash='cat /proc/mtd';boot='cat /proc/cmdline';version='cat /proc/version'
  g2d='ls -l /dev/g2d';cedar='ls -l /dev/cedar_dev';video='ls -l /dev/video0'
  fel_sysfs='ls -l /sys/class/sunxi_dump'
  modules='cat /proc/modules';interrupts='cat /proc/interrupts'
  mounts='cat /proc/mounts';partitions='cat /proc/partitions'
  dma='ls -l /dev/ion /dev/dma_heap /dev/dmabuf';display='ls -l /dev/disp /dev/fb0'
  graphics_class='ls -l /sys/class/graphics';g2d_class='ls -l /sys/class/g2d';
  dt_model='cat /proc/device-tree/model';dt_compatible='cat /proc/device-tree/compatible'
  dt_top='ls -l /proc/device-tree';fdt_available='ls -l /sys/firmware/fdt'
  nand_type='cat /sys/class/mtd/mtd0/type';nand_writesize='cat /sys/class/mtd/mtd0/writesize'
  nand_oobsize='cat /sys/class/mtd/mtd0/oobsize';nand_erasesize='cat /sys/class/mtd/mtd0/erasesize'
  nand_probe='dmesg | grep -i nand';spi_devices='ls -l /sys/bus/spi/devices'
  nand_driver_arch='cat /sys/nand_driver0/arch';nand_driver_version='cat /sys/nand_driver0/version'
  nand_device='ls -l /sys/class/mtd/mtd0/device'
  i2c_adapters='ls -l /sys/class/i2c-adapter';i2c_devices='ls -l /sys/bus/i2c/devices'
  i2c_nodes='ls -l /dev/i2c*';mtd_tools='ls -l /usr/sbin/nanddump /sbin/nanddump /bin/nanddump /usr/sbin/flash_erase /sbin/flash_erase /bin/busybox'
  mtd_sysfs='ls -l /sys/class/mtd/mtd0'
  mtd_applets='busybox'
  mtd_nodes='ls -l /dev/mtd*';mtd_uevent='cat /sys/class/mtd/mtd0/device/uevent'
  encoding_tools='ls -l /bin/base64 /usr/bin/base64 /bin/openssl /usr/bin/openssl /bin/hexdump /usr/bin/hexdump /bin/od /usr/bin/od /bin/xxd /usr/bin/xxd /bin/uuencode /usr/bin/uuencode /bin/gzip /bin/sha256sum /bin/toybox /bin/busybox /bin/dd /usr/bin/dd'
  encoder_resolution='which base64 openssl hexdump od xxd uuencode gzip sha256sum'
  hex_pilot='dd if=/dev/mtd0ro bs=256 count=1 2>/dev/null | hexdump -v -C'
  sys_bad_blocks='cat /sys/class/mtd/mtd3/bad_blocks';sys_bbt_blocks='cat /sys/class/mtd/mtd3/bbt_blocks'
  sys_ecc_failures='cat /sys/class/mtd/mtd3/ecc_failures';sys_corrected_bits='cat /sys/class/mtd/mtd3/corrected_bits'
  ubi_info='ls -l /sys/class/ubi';ubi_erase='cat /sys/class/ubi/ubi0/eraseblock_size'
 }
 if($UsbOnly){
  # A short, read-only USB/daemon snapshot. The existing cleanup below stops
  # the temporary adbd when this tool started it. No storage reads or gadget writes.
  $cmds=[ordered]@{
   kernel='uname -r'
   udc='ls /sys/class/udc'
   mounts='cat /proc/mounts'
   gadget_names='ls /sys/kernel/config/usb_gadget'
   sunxi_udc='cat /sys/kernel/config/usb_gadget/sunxi/UDC'
   g1_udc='cat /sys/kernel/config/usb_gadget/g1/UDC'
   ffs_ready='cat /sys/kernel/config/usb_gadget/g1/functions/ffs.adb/ready'
   ffs_endpoint_names='ls /dev/usb-ffs/adb'
   g1_adb_link='ls -l /sys/kernel/config/usb_gadget/g1/configs/c.1/ffs.adb'
   adbd_pid='pidof adbd'
   adbd_ffs_fd='ls -l /proc/$(pidof adbd)/fd | grep usb-ffs'
  }
 }
 foreach($name in $cmds.Keys){
  $report.adb[$name]=Adb "-s $device shell $($cmds[$name])" 6000
  Write-Host "$name : $($report.adb[$name].status)"
 }
 # A read-only ADB pull of the stock flattened device tree (if exposed).
 # Save on Windows only; it can include unique board configuration data.
 # Never commit it or publish it as an Actions artifact.
 if($report.adb.fdt_available.status -eq 0 -and $report.adb.fdt_available.stdout -match '/sys/firmware/fdt'){
  $stamp=[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
  $fdtDest=Join-Path $dir ('v851se-stock-fdt-'+$stamp+'.dtb')
  $report.adb.fdtPull=Adb ("-s {0} pull /sys/firmware/fdt `"{1}`"" -f $device,$fdtDest) 9000
  Write-Host "stock FDT pull: $($report.adb.fdtPull.status)"
 }
 if($ReadOnlyPilot){
  if($report.adb.mounts.stdout -match '(?m)^tmpfs\s+/tmp\s+tmpfs\s'){
   Write-Host 'Read-only 4 KiB boot0 pilot via RAM staging and binary ADB sync...'
   $report.adb.boot0Pilot=Read-Boot0Pilot
   Write-Host "boot0 pilot: $($report.adb.boot0Pilot.status)"
  }else{
   $report.adb.boot0Pilot=@{status='refused-tmp-not-verified-tmpfs'}
  }
 }
 if($BackupBoot0){
  if($report.adb.mounts.stdout -notmatch '(?m)^tmpfs\s+/tmp\s+tmpfs\s'){
   throw 'Refusing backup: RAM-backed /tmp not verified'
  }
  $backupTool=Join-Path $env:TEMP 'carlinkit-read-mtd-tmpfs.ps1'
  if(-not(Test-Path -LiteralPath $backupTool -PathType Leaf)){
   throw 'RAM-backed backup helper not staged'
  }
  $backupDir=Join-Path $env:LOCALAPPDATA 'Carlinkit\private-backups\v851se'
  $shell=(Get-Process -Id $PID).Path
  Write-Host 'Reading 1 MiB from boot0ro via 256 KiB tmpfs chunks, twice...'
  $lines=@(& $shell -NoLogo -NoProfile -File $backupTool -AdbExe $adb -Device $device -OutputDirectory $backupDir)
  if($LASTEXITCODE -ne 0){throw "Read-only backup helper failed (exit $LASTEXITCODE)"}
  $jsonLine=@($lines|Where-Object{$_ -is [string] -and $_.TrimStart().StartsWith('{')})|Select-Object -Last 1
  if(-not $jsonLine){throw 'No backup verification metadata returned'}
  $report.adb.boot0Backup=$jsonLine|ConvertFrom-Json
  if($report.adb.boot0Backup.status -ne 'ok' -or -not $report.adb.boot0Backup.twoIndependentReadsMatch){
   throw 'Read-only backup not independently verified'
  }
  Write-Host 'Read-only boot0 backup complete: exactly 1 MiB; two matching hashes.'
 }

 if($BackupSmallPartitions){
  if($report.adb.mounts.stdout -notmatch '(?m)^tmpfs\s+/tmp\s+tmpfs\s'){
   throw 'Refusing backup: RAM-backed /tmp not verified'
  }
  $backupTool=Join-Path $env:TEMP 'carlinkit-read-mtd-tmpfs.ps1'
  if(-not(Test-Path -LiteralPath $backupTool -PathType Leaf)){
   throw 'RAM-backed backup helper not staged'
  }
  $backupDir=Join-Path $env:LOCALAPPDATA 'Carlinkit\private-backups\v851se'
  $shell=(Get-Process -Id $PID).Path
  $report.adb.smallBackups=@()
  foreach($part in @('uboot','secure_storage')){
   # Skip only an existing double-read image matching its private manifest.
   $expect=if($part -eq 'uboot'){@{source='/dev/mtd1ro';bytes=3145728}}else{@{source='/dev/mtd2ro';bytes=1048576}}
   $found=$false
   if(Test-Path -LiteralPath $backupDir){
    foreach($mf in @(Get-ChildItem -LiteralPath $backupDir -Filter "v851se-$part-*.bin.manifest.json" -File)){
     try{
      $meta=Get-Content -LiteralPath $mf.FullName -Raw|ConvertFrom-Json
      $bin=$mf.FullName.Substring(0,$mf.FullName.Length-'.manifest.json'.Length)
      if($meta.source -ne $expect.source -or $meta.bytes -ne $expect.bytes -or -not $meta.twoIndependentReadsMatch){continue}
      if(-not(Test-Path -LiteralPath $bin -PathType Leaf)){continue}
      if((Get-Item -LiteralPath $bin).Length -ne $expect.bytes){continue}
      $sha=(Get-FileHash -LiteralPath $bin -Algorithm SHA256).Hash.ToLowerInvariant()
      if($sha -ne $meta.sha256){continue}
      $report.adb.smallBackups+= @{status='existing-verified';bytes=$expect.bytes;sha256=$sha;localFile=$bin;twoIndependentReadsMatch=$true}
      Write-Host "Read-only $part backup: already verified on this host; skipping duplicate read."
      $found=$true
      break
     }catch{continue}
    }
   }
   if($found){continue}
   Write-Host "Read-only ${part}: 256 KiB RAM chunks, two independent reads"
   $lines=@(& $shell -NoLogo -NoProfile -File $backupTool -AdbExe $adb -Device $device -OutputDirectory $backupDir -Partition $part)
   if($LASTEXITCODE -ne 0){throw "Read-only $part backup failed (exit $LASTEXITCODE)"}
   $jsonLine=@($lines|Where-Object{$_ -is [string] -and $_.TrimStart().StartsWith('{')})|Select-Object -Last 1
   if(-not $jsonLine){throw "No verification metadata returned for $part"}
   $record=$jsonLine|ConvertFrom-Json
   if($record.status -ne 'ok' -or -not $record.twoIndependentReadsMatch){
    throw "Read-only $part backup not independently verified"
   }
   $report.adb.smallBackups+= $record
   Write-Host "Read-only $part backup complete: $($record.bytes) bytes, matching hashes"
  }
 }

 if($ProbeSecureStorage){
  if($report.adb.mounts.stdout -notmatch '(?m)^tmpfs\s+/tmp\s+tmpfs\s'){
   throw 'Refusing secure-storage probe: /tmp is not verified tmpfs'
  }
  $remote='/tmp/catplay-mtd2-probe-'+[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')+'.bin'
  try{
   # This probe reads only 4 KiB, copies it into RAM, and returns file
   # metadata. It does not retrieve or log factory data bytes.
   $read=Adb "-s $device shell dd if=/dev/mtd2ro of=$remote bs=4096 count=64" 9000
   $stat=Adb "-s $device shell ls -l $remote" 4000
   $report.adb.secureStorageProbe=@{
    readStatus=$read.status;readMessage=$read.stdout;readError=$read.stderr
    statStatus=$stat.status;statMessage=$stat.stdout;statError=$stat.stderr
   }
   Write-Host "secure_storage 256KiB staging: read=$($read.status); stat=$($stat.status)"
  }finally{
   $cleanup=Adb "-s $device shell rm -f $remote" 4000
   $report.adb.secureStorageProbeCleanup=$cleanup.status
  }
 }

 if($BackupSys){
  if($report.adb.mounts.stdout -notmatch '(?m)^tmpfs\s+/tmp\s+tmpfs\s'){
   throw 'Refusing sys backup: /tmp not verified RAM-backed'
  }
  if($report.adb.flash.stdout -notmatch '(?m)^mtd3:\s+07b00000\s+00040000\s+"sys"'){
   throw 'Refusing sys backup: MTD3 geometry differs from expected 123 MiB'
  }
  $backupTool=Join-Path $env:TEMP 'carlinkit-read-mtd-sys.ps1'
  if(-not(Test-Path -LiteralPath $backupTool -PathType Leaf)){throw 'Sys backup helper not staged'}
  $backupDir=Join-Path $env:LOCALAPPDATA 'Carlinkit\private-backups\v851se'
  $shell=(Get-Process -Id $PID).Path
  Write-Host 'Resuming read-only sys MTD3 capture in 256 KiB SHA256-checked chunks'
  $lines=@(& $shell -NoLogo -NoProfile -File $backupTool -AdbExe $adb -Device $device -OutputDirectory $backupDir -MaxNewChunks $SysMaxNewChunks)
  if($LASTEXITCODE -ne 0){throw "Read-only sys capture failed (exit $LASTEXITCODE)"}
  $jsonLine=@($lines|Where-Object{$_ -is [string] -and $_.TrimStart().StartsWith('{')})|Select-Object -Last 1
  if(-not $jsonLine){throw 'Sys backup helper returned no metadata'}
  $report.adb.sysBackup=$jsonLine|ConvertFrom-Json
  Write-Host "Sys status: $($report.adb.sysBackup.status); pass1=$($report.adb.sysBackup.pass1Chunks)/492; pass2=$($report.adb.sysBackup.pass2Chunks)/492; new=$($report.adb.sysBackup.newChunksThisRun)"
 }

 if($ProbeNand){
  # The dedicated helper checks /tmp repeatedly because vendor ADB sometimes truncates stdout.
  $pilot=Join-Path $env:TEMP 'carlinkit-read-mtd-oob-pilot.ps1'
  if(-not(Test-Path -LiteralPath $pilot -PathType Leaf)){throw 'Read-only NAND helper not staged'}
  $backupDir=Join-Path $env:LOCALAPPDATA 'Carlinkit\private-backups\v851se\oob-pilot'
  $shell=(Get-Process -Id $PID).Path
  $lines=@(& $shell -NoLogo -NoProfile -File $pilot -AdbExe $adb -Device $device -OutputDirectory $backupDir)
  $code=$LASTEXITCODE
  $jsonLine=@($lines|Where-Object{$_ -is [string] -and $_.TrimStart().StartsWith('{')})|Select-Object -Last 1
  if($jsonLine){$report.adb.nandProbe=$jsonLine|ConvertFrom-Json}
  if($code -ne 0){throw "Read-only NAND pilot failed: exit $code"}
  Write-Host "Read-only NAND geometry/badblock check finished; private report recorded."
 }

}finally{
 if($StartAdb -and $report.start -and $report.start -ne 'skipped: already open' -and $report.after -eq 'open'){
  $report.cleanup.adbStop=Adb "-s $device shell killall adbd" 3500
  $report.cleanup.disconnect=Adb "disconnect $device" 3000
  if((Port 5555) -eq 'open'){$report.cleanup.cgiStop=Cgi 'stop'}
  $report.cleanup.after=Port 5555
  if($report.cleanup.after -eq 'open'){Write-Warning 'ADB remains open; power-cycle the dongle to disable it.'}
 }
 $report.finishedUTC=[DateTime]::UtcNow.ToString('o')
 $report|ConvertTo-Json -Depth 9|Set-Content -Encoding UTF8 -LiteralPath $path
 Write-Host "Private report: $path"
 Write-Host 'Reconnect to your normal Wi-Fi.'
}

