# One bounded, user-approved stock V851SE volatile USB/ADB trial.
# Runs independently on Windows PowerShell 7 (not through WSL during Wi-Fi switch).
# Host Wi-Fi guard is a separate Windows process. On-target watchdog is separate.
param(
 [switch]$Execute,
 [switch]$InspectOnly,
 [switch]$WifiGuard,
 [string]$RunId,
 [string]$HomeProfile,
 [string]$TargetScript,
 [string]$TargetProfile='VehiConn_5CCD',
 [string]$WifiInterface='WiFi',
 [int]$GuardDelaySeconds=165
)
$ErrorActionPreference='Stop'
$ip='192.168.50.100';$device="$ip`:5555";$remote='/tmp/catplay-g1-volatile-once.sh'
$root=Join-Path $env:TEMP 'carlinkit-diag-reports'
$null=New-Item -ItemType Directory -Force -Path $root
if(-not $RunId){$RunId=[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')+'-g1-once'}
$log=Join-Path $root "g1-$RunId.log"
$marker=Join-Path $root "g1-$RunId-wifi-restored.marker"
$adb=Join-Path $env:TEMP 'carlinkit-platform-tools\platform-tools\adb.exe'
function Log([string]$message){
 $line='[{0}] {1}' -f [DateTime]::Now.ToString('yyyy-MM-dd HH:mm:ss'),$message
 Add-Content -LiteralPath $log -Value $line -Encoding UTF8
 Write-Host $line
}
function WlanProfile {
 $text=netsh wlan show interfaces | Out-String
 if($LASTEXITCODE -ne 0){throw 'Windows WLAN inspection failed'}
 $m=[regex]::Match($text,'(?m)^[ \t]*Profile[ \t]*:[ \t]*(.+?)[ \t]*$')
 if(-not $m.Success){return ''}
 return $m.Groups[1].Value.Trim()
}
function ConnectWlan([string]$profile){
 $null=netsh wlan connect name="$profile" interface="$WifiInterface"
 return ($LASTEXITCODE -eq 0)
}
function WaitWlan([string]$profile,[bool]$RequireDongle,[int]$seconds){
 $deadline=[DateTime]::UtcNow.AddSeconds($seconds)
 do {
  if((WlanProfile) -eq $profile){
   if(-not $RequireDongle){return $true}
   $ips=@(Get-NetIPAddress -InterfaceAlias $WifiInterface -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object IPAddress)
   if(@($ips | Where-Object {$_ -like '192.168.50.*'}).Count -gt 0){return $true}
  }
  Start-Sleep -Seconds 2
 }while([DateTime]::UtcNow -lt $deadline)
 return $false
}
function Port([int]$port){
 $c=[System.Net.Sockets.TcpClient]::new()
 try{
  $a=$c.BeginConnect($ip,$port,$null,$null)
  if(-not $a.AsyncWaitHandle.WaitOne(1000)){return $false}
  $c.EndConnect($a);return $true
 }catch{return $false}finally{$c.Dispose()}
}
function RunAdb([string]$arguments,[int]$timeoutMs=7000){
 $p=[System.Diagnostics.Process]::new()
 $p.StartInfo.FileName=$adb;$p.StartInfo.Arguments=$arguments
 $p.StartInfo.UseShellExecute=$false;$p.StartInfo.CreateNoWindow=$true
 $p.StartInfo.RedirectStandardOutput=$true;$p.StartInfo.RedirectStandardError=$true
 try{
  $null=$p.Start()
  # Drain both redirected pipes concurrently BEFORE waiting for the child.
  # ADB diagnostics can exceed a Windows pipe buffer and otherwise deadlock
  # WaitForExit, defeating the independent rollback window.
  $stdoutTask=$p.StandardOutput.ReadToEndAsync()
  $stderrTask=$p.StandardError.ReadToEndAsync()
  if(-not $p.WaitForExit($timeoutMs)){
   try{$p.Kill($true)}catch{}
   return @{code=-1;output='timeout'}
  }
  # Do not wait forever if a descendant inherited an output handle.
  if(-not $stdoutTask.Wait(750) -or -not $stderrTask.Wait(750)){
   return @{code=-2;output='pipe-drain-timeout'}
  }
  return @{code=$p.ExitCode;output=($stdoutTask.Result+$stderrTask.Result)}
 }catch{return @{code=-2;output='execution-error'}}finally{$p.Dispose()}
}
function CaptureFailedStage([hashtable]$result) {
 # Store exact ADB diagnostic privately on Windows. Never write its raw bytes
 # to Git or main logs (device paths or identifiers may be present).
 $code=[int]$result.code
 $raw=[string]$result.output
 if($raw.Length -gt 8192){$raw=$raw.Substring(0,8192)}
 $private=Join-Path $root ("g1-$RunId-adb-push-error.private.txt")
 [System.IO.File]::WriteAllText($private,$raw)
 Log "RAM_STAGING_FAILED_ADB_CODE=$code`_OUTPUT_CHARS=$($raw.Length)`_WIN_SOURCE_PRESENT=$(Test-Path -LiteralPath $TargetScript)`_SOURCE_BYTES=$((Get-Item -LiteralPath $TargetScript).Length)"
}
function StartNativeTargetProcess {
 # Windows-local tracked process, no shell background '&'/quoting ambiguity.
 # Actual target start MUST be independently acknowledged by a RAM marker.
 $proc=[System.Diagnostics.Process]::new()
 $proc.StartInfo.FileName=$adb
 $proc.StartInfo.UseShellExecute=$false
 $proc.StartInfo.CreateNoWindow=$true
 $proc.StartInfo.RedirectStandardOutput=$true
 $proc.StartInfo.RedirectStandardError=$true
 foreach($a in @('-s',$device,'shell','/usr/bin/setsid','/bin/sh',$remote,'start')){
  $proc.StartInfo.ArgumentList.Add($a)
 }
 try {
  $null=$proc.Start()
  # Drain immediately: even a short-lived ADB child can fill redirected
  # pipes and block its own exit, preventing the target-armed handshake.
  $script:nativeOutputTasks=@($proc.StandardOutput.ReadToEndAsync(),$proc.StandardError.ReadToEndAsync())
  return $proc
 }catch { $proc.Dispose(); throw 'Native ADB target launch could not start' }
}
function CaptureNativeTargetProcessDiagnostic([System.Diagnostics.Process]$proc){
 if($null -eq $proc){return}
 try{
  if($proc.HasExited){
   if($null -eq $script:nativeOutputTasks -or $script:nativeOutputTasks.Count -ne 2){throw 'Native pipe drains missing'}
   if(-not $script:nativeOutputTasks[0].Wait(750) -or -not $script:nativeOutputTasks[1].Wait(750)){
    Log 'NATIVE_TARGET_PROCESS_PIPE_DRAIN_TIMEOUT'
    return
   }
   $stdout=$script:nativeOutputTasks[0].Result
   $stderr=$script:nativeOutputTasks[1].Result
   if($stdout.Length -gt 8192){$stdout=$stdout.Substring(0,8192)}
   if($stderr.Length -gt 8192){$stderr=$stderr.Substring(0,8192)}
   [System.IO.File]::WriteAllText((Join-Path $root "g1-$RunId-native-target-stdout.private.txt"),$stdout)
   [System.IO.File]::WriteAllText((Join-Path $root "g1-$RunId-native-target-stderr.private.txt"),$stderr)
   Log "NATIVE_TARGET_PROCESS_EXIT=$($proc.ExitCode)_STDOUT_CHARS=$($stdout.Length)_STDERR_CHARS=$($stderr.Length)"
  }else{
   Log 'NATIVE_TARGET_PROCESS_STILL_RUNNING_UNVERIFIED'
  }
 }catch{Log 'NATIVE_TARGET_PROCESS_DIAGNOSTIC_UNAVAILABLE'}
}
function WaitForTargetArmed([System.Diagnostics.Process]$proc){
 # `setsid` is a separate, stock BusyBox utility and may intentionally fork;
 # the Windows adb launcher PID exiting does NOT imply its target child died.
 # Confirm exact RAM marker over TCP ADB. Never treat a process exit as proof.
 $deadline=[DateTime]::UtcNow.AddSeconds(30)
 do{
  $check=RunAdb "-s $device shell /bin/cat /tmp/catplay-volatile-g1-once/armed" 2200
  if($check.code -eq 0 -and $check.output.Trim() -ceq 'ARMED'){
   return $true
  }
  Start-Sleep -Milliseconds 500
 }while([DateTime]::UtcNow -lt $deadline)
 return $false
}
function CaptureTargetFailureTrace {
 # Private Windows-only evidence; never print secrets from shell or device.
 # Read-only on target. Small fixed whitelist, bounded timeouts and log size.
 foreach($request in @(
   @{name='target_runtime_log';path='/tmp/catplay-volatile-g1-once/log'},
   @{name='target_watchdog_log';path='/tmp/catplay-volatile-g1-once/watchdog.log'},
   @{name='target_arm_marker';path='/tmp/catplay-volatile-g1-once/armed'},
   @{name='old_shell_launch_error';path='/tmp/catplay-g1-launch.err'}
 )) {
  $trace=RunAdb ("-s {0} shell /bin/cat {1}" -f $device,$request.path) 2500
  $text=if($trace.output.Length -gt 8192){$trace.output.Substring(0,8192)}else{$trace.output}
  $private=Join-Path $root ("g1-{0}-{1}.private.txt" -f $RunId,$request.name)
  [System.IO.File]::WriteAllText($private,$text)
  Log ("TARGET_FORENSIC_{0}_ADB_CODE={1}_BYTES={2}" -f $request.name,$trace.code,$text.Length)
 }
}
function CaptureTargetMemorySnapshot {
 # Read-only target stock-kernel diagnostics. Keep full procfs output PRIVATE
 # on Windows; expose only fixed whitelist counters in the main run log.
 # Avoid /proc/slabinfo and full dmesg here: large outputs may fill the
 # Windows child-process pipe before its bounded WaitForExit completes.
 $requests=@(
  @{name='meminfo'; path='/proc/meminfo'},
  @{name='buddyinfo'; path='/proc/buddyinfo'},
  @{name='vmstat'; path='/proc/vmstat'},
  @{name='zoneinfo'; path='/proc/zoneinfo'},
  @{name='stock_udc'; path='/sys/kernel/config/usb_gadget/sunxi/UDC'},
  @{name='vm_min_free_kbytes'; path='/proc/sys/vm/min_free_kbytes'},
  @{name='proc_mounts'; path='/proc/mounts'},
  # Target-filtered, read-only probes. Never cat unfiltered /proc/kallsyms,
  # /proc/slabinfo or ftrace functions: Windows child pipes are bounded.
  @{name='kallsyms_gadgets_make'; command='/bin/grep gadgets_make /proc/kallsyms'},
  @{name='kallsyms_configfs_mkdir'; command='/bin/grep configfs_mkdir /proc/kallsyms'},
  @{name='slab_configfs'; command='/bin/grep configfs /proc/slabinfo'},
  @{name='tracing_dir'; command='/bin/ls -ld /sys/kernel/debug/tracing /sys/kernel/tracing'},
  @{name='tracing_gadgets_make'; command='/bin/grep gadgets_make /sys/kernel/debug/tracing/available_filter_functions'},
  @{name='previous_ram_trial_dir'; command='/bin/ls -ld /tmp/catplay-volatile-g1-once'},
  @{name='g1_root_state'; command='/bin/ls -ld /sys/kernel/config/usb_gadget/g1'},
  # TinyVision's optional CONFIG_USB_CONFIGFS_UEVENT Android path can
  # misreport class-device creation failures as ENOMEM. These are only
  # read-only existence checks, NOT proof that stock enabled the option.
  @{name='android_class'; command='/bin/ls -ld /sys/class/android_usb'},
  @{name='android0_class'; command='/bin/ls -ld /sys/class/android_usb/android0'},
  @{name='android0_devices'; command='/bin/ls -ld /sys/devices/virtual/android_usb/android0'},
  @{name='kernel_config_gz'; command='/bin/ls -l /proc/config.gz'}
  # Read-only existing-gadget inventory. Never expose descriptor strings or modify the bound root.
  @{name='sunxi_functions'; command='/bin/ls -l /sys/kernel/config/usb_gadget/sunxi/functions'},
  @{name='sunxi_configs'; command='/bin/ls -l /sys/kernel/config/usb_gadget/sunxi/configs'},
  @{name='sunxi_config_links'; command='/bin/ls -l /sys/kernel/config/usb_gadget/sunxi/configs/*'},
  @{name='sunxi_ffs_adb_ready'; command='/bin/cat /sys/kernel/config/usb_gadget/sunxi/functions/ffs.adb/ready'},
  @{name='adb_functionfs_mountpoint'; command='/bin/ls -ld /dev/usb-ffs/adb'}
 )
 foreach($request in $requests){
  $command=if($request.ContainsKey('command')){$request.command}else{"/bin/cat {0}" -f $request.path}
  $probe=RunAdb ("-s {0} shell {1}" -f $device,$command) 3500
  $raw=[string]$probe.output
  if($raw.Length -gt 8192){$raw=$raw.Substring(0,8192)}
  $private=Join-Path $root ("g1-{0}-kernel-{1}.private.txt" -f $RunId,$request.name)
  [System.IO.File]::WriteAllText($private,$raw)
  # adb shell transport can return code zero even when the remote BusyBox
  # grep/ls/cat failed. Never mark a missing tracing/slab path as supported.
  $targetStatus='UNKNOWN'
  if($probe.code -ne 0){$targetStatus='ADB_FAILED'}
  elseif($raw -match '(?i)(No such file or directory|not found|Permission denied|cannot open)'){$targetStatus='TARGET_ERROR'}
  elseif([string]::IsNullOrWhiteSpace($raw)){$targetStatus='EMPTY'}
  else{$targetStatus='OUTPUT_PRESENT'}
  Log ("TARGET_KERNEL_{0}_ADB_CODE={1}_CHARS={2}_TARGET_STATUS={3}" -f $request.name,$probe.code,$raw.Length,$targetStatus)
  if($request.name -eq 'meminfo' -and $targetStatus -eq 'OUTPUT_PRESENT'){
   $map=@{}
   foreach($line in ($raw -split "`n")){
    if($line -match '^(MemTotal|MemFree|MemAvailable|Cached|Slab|SReclaimable|SUnreclaim|CmaTotal|CmaFree):\s*(\d+)\s+kB'){
     $map[$Matches[1]]=[long]$Matches[2]
    }
   }
   foreach($key in @('MemTotal','MemFree','MemAvailable','Cached','Slab','CmaTotal','CmaFree')){
    if($map.ContainsKey($key)){Log ("TARGET_MEMORY_{0}_KB={1}" -f $key,$map[$key])}
   }
  }
 }
}
function SendSingleGo {
 # ADB push one ASCII token avoids remote sh quoting or applet dependencies.
 $token=Join-Path $root "g1-$RunId-go.token"
 try {
  [System.IO.File]::WriteAllBytes($token,[System.Text.Encoding]::ASCII.GetBytes("GO`n"))
  $result=RunAdb ("-s {0} push `"{1}`" /tmp/catplay-volatile-g1-once/go" -f $device,$token) 7500
  return ($result.code -eq 0)
 }finally{
  Remove-Item -LiteralPath $token -Force -ErrorAction SilentlyContinue
 }
}
function CgiStartAdbd {
 $uri="http://$ip/cgi-bin/submition.cgi?filename=a;adbd&"
 $req=[System.Net.HttpWebRequest][System.Net.WebRequest]::Create($uri)
 $req.Method='POST';$req.Proxy=$null;$req.AllowAutoRedirect=$false
 $req.ContentType='application/x-www-form-urlencoded';$req.Timeout=3500;$req.ReadWriteTimeout=3500;$req.ContentLength=1
 try{
  $s=$req.GetRequestStream();try{$s.Write([byte[]](120),0,1)}finally{$s.Dispose()}
  $res=$req.GetResponse();try{return 'http-response'}finally{$res.Dispose()}
 }catch{return 'http-failed-or-timeout'}
}
function CgiStopTemporaryAdbd {
 $uri=('http://{0}/cgi-bin/submition.cgi?filename=a;killall'+'$'+'{{IFS}}adbd&') -f $ip
 $req=[System.Net.HttpWebRequest][System.Net.WebRequest]::Create($uri)
 $req.Method='POST';$req.Proxy=$null;$req.AllowAutoRedirect=$false
 $req.Timeout=3000;$req.ReadWriteTimeout=3000;$req.ContentLength=1
 try{
  $stream=$req.GetRequestStream();try{$stream.Write([byte[]](120),0,1)}finally{$stream.Dispose()}
  $res=$req.GetResponse();try{return 'http-response'}finally{$res.Dispose()}
 }catch{return 'http-failed-or-timeout'}
}
function TestExactStockVersionText([string]$body) {
 if(-not $body -or $body.Length -gt 12000){throw 'Invalid version response size'}
  # Verified original vendor CGI returns plain text `key:value` lines,
  # NOT JSON. Reject duplicate/missing/conflicting identity keys.
  $expected=[ordered]@{
   system_version='202507291728CA'
   product_Model='v851se-yunlian-cp'
   platform='v851se'
   custom='yunlian'
  }
  $entries=[regex]::Matches($body,
    '(?m)^[ \t]*(system_version|product_Model|platform|custom)[ \t]*:[ \t]*([^\r\n]*)$',
    [System.Text.RegularExpressions.RegexOptions]::CultureInvariant)
  if($entries.Count -ne $expected.Count){throw 'Wrong identity key count'}
  $found=@{}
  foreach($entry in $entries){
   $key=$entry.Groups[1].Value
   if($found.ContainsKey($key)){throw 'Duplicate version identity key'}
   $found[$key]=$entry.Groups[2].Value.Trim()
  }
  foreach($key in $expected.Keys){
   if(-not $found.ContainsKey($key) -or $found[$key] -cne $expected[$key]){
    throw 'Stock identity mismatch'
   }
  }
 return $true
}
function VerifyExactStockIdentity {
 # Read-only CGI. Never log its raw response (may include device UUID).
 $req=[System.Net.HttpWebRequest][System.Net.WebRequest]::Create("http://$ip/cgi-bin/getversion.cgi")
 $req.Method='GET';$req.Proxy=$null;$req.AllowAutoRedirect=$false
 $req.Timeout=2500;$req.ReadWriteTimeout=2500
 $res=$null
 try {
  $res=[System.Net.HttpWebResponse]$req.GetResponse()
  if([int]$res.StatusCode -ne 200){throw 'Version CGI did not return HTTP 200'}
  if($res.ContentLength -gt 12000){throw 'Version response exceeds bounded size'}
  $reader=[System.IO.StreamReader]::new($res.GetResponseStream())
  try {
   $body=$reader.ReadToEnd()
  }finally{$reader.Dispose()}
  if(-not (TestExactStockVersionText $body)){throw 'Stock version identity mismatch'}
  return $true
 }catch{
  # Explicitly remove network exception details; never leak raw body/UUID.
  throw 'Exact stock version validation failed; no state change authorised'
 }finally{if($res){$res.Dispose()}}
}
# USBIPD's attach state is advisory; Windows Wi-Fi switches may change
# `Attached` to `Shared (forced)` while the same dongle is still forwarded to
# WSL. Fail closed unless native PnP AND WSL's actual raw bytes agree.
function TestUsbIpdTargetLine([string]$text){
 $matches=[regex]::Matches($text,'(?m)^[ \t]*1-2[ \t]+05ac:12a8[ \t]+.+?[ \t]+(Attached|Shared \(forced\))[ \t\r]*$',
   [System.Text.RegularExpressions.RegexOptions]::CultureInvariant)
 $total=[regex]::Matches($text,'(?m)^[ \t]*[^ \t\r\n]+[ \t]+05ac:12a8[ \t]+',
   [System.Text.RegularExpressions.RegexOptions]::CultureInvariant)
 return ($matches.Count -eq 1 -and $total.Count -eq 1)
}
function TestStockDescriptorBytesViaWsl {
 # Do NOT use `wc -c` on USB sysfs: it reports fake st_size=65553.
 # Byte-read exact stock 385 bytes and SHA-256 through Windows-local WSL.
 # Keep the descriptor content off both output logs and Git.
 # WSL VHCI port names are dynamic (e.g. 1-1, 1-2, 1-4) and are NOT
 # Windows usbipd physical BUSID 1-2. Require exactly one matching WSL
 # VID/PID candidate; identical clones are ambiguous, not interchangeable.
 $script=@'
import hashlib,pathlib
root=pathlib.Path('/sys/bus/usb/devices')
candidates=[]
for d in root.iterdir():
    try:
        if (d/'idVendor').read_text().strip().lower() != '05ac': continue
        if (d/'idProduct').read_text().strip().lower() != '12a8': continue
        candidates.append(d)
    except (OSError, ValueError):
        continue
if len(candidates) != 1:
    print('AMBIGUOUS_OR_ABSENT')
else:
    data=(candidates[0]/'descriptors').read_bytes()
    print(len(data),hashlib.sha256(data).hexdigest())
'@
 $process=[System.Diagnostics.Process]::new()
 $process.StartInfo.FileName=(Get-Command wsl.exe -ErrorAction Stop).Source
 $process.StartInfo.UseShellExecute=$false
 $process.StartInfo.CreateNoWindow=$true
 $process.StartInfo.RedirectStandardOutput=$true
 $process.StartInfo.RedirectStandardError=$true
 $process.StartInfo.ArgumentList.Add('--exec')
 $process.StartInfo.ArgumentList.Add('/usr/bin/python3')
 $process.StartInfo.ArgumentList.Add('-c')
 $process.StartInfo.ArgumentList.Add($script)
 try {
  $null=$process.Start()
  # Drain both pipes while waiting: synchronous post-exit reads can deadlock
  # if the WSL process fills stderr before it exits.
  $stdoutTask=$process.StandardOutput.ReadToEndAsync()
  $stderrTask=$process.StandardError.ReadToEndAsync()
  if(-not $process.WaitForExit(12000)){
   try{$process.Kill($true)}catch{}
   throw 'WSL raw descriptor check timed out'
  }
  if(-not [System.Threading.Tasks.Task]::WaitAll(@($stdoutTask,$stderrTask),2000)){
   throw 'WSL raw descriptor output drain timed out'
  }
  $out=$stdoutTask.Result.Trim()
  $null=$stderrTask.Result
  if($process.ExitCode -ne 0){return $false}
  return ($out -ceq '385 fa93fc7eae44a864341b60927565204844a9489fab1d59e205cf29b1ed1319db')
 }catch{
  return $false
 }finally{$process.Dispose()}
}
function VerifyUsbIpd {
 $text=(usbipd.exe list | Out-String)
 if($LASTEXITCODE -ne 0 -or -not (TestUsbIpdTargetLine $text)){
  throw 'Exact physical USBIPD BUSID/VID/PID/state check failed'
 }
 $pnp=@(Get-PnpDevice -PresentOnly | Where-Object {
  $_.InstanceId -like 'USB\VID_05AC&PID_12A8*' -and $_.Status -eq 'OK'
 })
 if($pnp.Count -ne 1){throw 'Exact stock USB Windows PnP identity/status check failed'}
 if(-not (TestStockDescriptorBytesViaWsl)){
  throw 'WSL actual USB descriptor size/SHA-256 mismatch or read failure'
 }
}
function RestoreHome([string]$profile){
 for($i=0;$i -lt 3;$i++){
  $null=ConnectWlan $profile
  if(WaitWlan $profile $false 20){return $true}
 }
 return $false
}
if($WifiGuard){
 if(-not $HomeProfile){throw 'WifiGuard needs original profile'}
 Log "Independent host Wi-Fi guard armed: $GuardDelaySeconds seconds"
 Start-Sleep -Seconds $GuardDelaySeconds
 if(Test-Path -LiteralPath $marker){Log 'Main process restored Wi-Fi';exit 0}
 if((WlanProfile) -eq $HomeProfile){Log 'Home Wi-Fi already active';exit 0}
 $ok=RestoreHome $HomeProfile
 Log "Guard restoration status=$ok"
 exit $(if($ok){0}else{3})
}
if(-not (Test-Path -LiteralPath $adb)){throw 'Windows adb.exe missing'}
if(-not (Test-Path -LiteralPath $TargetScript)){throw 'Approved volatile target shell script missing'}
if($TargetScript -notlike '*.sh'){throw 'Not a shell script'}
$original=WlanProfile
if(-not $original -or $original -eq $TargetProfile){throw 'Home profile unknown or already on dongle Wi-Fi'}
if(-not ((netsh wlan show profiles | Out-String) -match [regex]::Escape($TargetProfile))){throw 'Saved dongle Wi-Fi profile missing'}
VerifyUsbIpd
Log "Validated home profile, dongle profile, target script and exact physical USB 1-2 identity/raw descriptors. mode=$(if($InspectOnly){'forensic-readonly'}elseif($Execute){'execute'}else{'dry-run'})"
if(-not $Execute -and -not $InspectOnly){Log 'Dry-run completed; no Wi-Fi, target or USB writes';exit 0}
$started=$false;$restored=$false;$launched=$false;$preflight=$false;$temporaryAdbd=$false;$stockReturn=$false
try{
 $shell=(Get-Command pwsh.exe).Source
 $args=@('-NoLogo','-NoProfile','-File',('"'+$PSCommandPath+'"'),'-WifiGuard','-RunId',$RunId,'-HomeProfile',('"'+$original+'"'),'-GuardDelaySeconds',"$GuardDelaySeconds")
 $guard=Start-Process -FilePath $shell -ArgumentList $args -WindowStyle Hidden -PassThru
 if(-not $guard -or -not $guard.Id){throw 'Could not start detached Windows Wi-Fi guard'}
 $started=$true
 Log "Detached Windows watchdog PID=$($guard.Id)"
 $null=ConnectWlan $TargetProfile
 if(-not (WaitWlan $TargetProfile $true 58)){throw 'Dongle Wi-Fi association failed'}
 Log 'Dongle Wi-Fi associated'
 if(-not (Port 80)){throw 'Dongle HTTP unreachable'}
 if(-not (VerifyExactStockIdentity)){throw 'Stock firmware mismatch'}
 Log 'Exact stock firmware identity verified by read-only version CGI'
 $server=RunAdb 'start-server' 10000
 if($server.code -ne 0){throw 'Windows ADB server failed to start'}
 if(-not (Port 5555)){
  $out=CgiStartAdbd
  $temporaryAdbd=$true
  Log "One approved volatile TCP adbd activation: $out"
  $found=$false
  for($i=0;$i -lt 14;$i++){
   if(Port 5555){$found=$true;break}
   Start-Sleep -Milliseconds 500
  }
  if(-not $found){throw 'TCP ADB did not open after single approved activation'}
 }
 $c=RunAdb "connect $device" 9000
 Log "ADB connect exit=$($c.code)"
 $state=RunAdb "-s $device get-state" 4500
 if($state.code -ne 0 -or $state.output.Trim() -ne 'device'){throw 'TCP ADB device state not ready'}
 Log 'TCP ADB device ready'
 if($InspectOnly){
  # Capture current stock memory/allocator state without creating a gadget.
  CaptureTargetMemorySnapshot
  # Previous run's RAM trace before any new start, cleanup, or UDC change.
  CaptureTargetFailureTrace
  Log 'READ_ONLY_TARGET_FORENSICS_COMPLETED_NO_GADGET_CHANGE'
  $stockReturn=$true
  $preflight=$true
  return
 }
 # The exact stock gadgets_make hardcodes android0 and maps device_create
 # failures to ENOMEM. Refuse a second root before any RAM staging: avoid
 # known futile ADB push/EOF and repeated potential vendor error-path leaks.
 # A missing path is signalled by nonzero exit; unknown/timeout is fail closed.
 foreach($androidPath in @('/sys/class/android_usb/android0','/sys/devices/virtual/android_usb/android0')){
  # The class entry may be a symlink. Check both the class and canonical
  # virtual-device path; a disappearing/unknown path must fail closed.
  $android0=RunAdb "-s $device shell /bin/ls -ld $androidPath" 4000
  if($android0.code -eq 0){
   Log 'STOCK_ANDROID0_PRESENT_G1_BLOCKED_BEFORE_PUSH'
   throw 'Existing stock android0 prevents second gadget root: no gadget/UDC changes'
  }
  if($android0.code -ne 1 -or $android0.output -notmatch '(?i)(No such file or directory|not found)'){
   Log "STOCK_ANDROID0_CHECK_INDETERMINATE_ADB_CODE=$($android0.code)"
   throw 'Cannot prove android0 absence: no gadget/UDC changes'
  }
 }
 $push=RunAdb ("-s {0} push `"{1}`" {2}" -f $device,$TargetScript,$remote) 9000
 if($push.code -ne 0){
  CaptureFailedStage $push
  # ADB may report "1 file pushed" yet fail its final copy-response with
  # EOF. The remote file might exist, but it is NOT verified. Never infer
  # successful staging from that text or retry a potentially unstable adbd.
  if($push.output -match 'failed to read copy response: EOF'){
   Log 'RAM_STAGING_AMBIGUOUS_EOF_ABORT_NO_RETRY'
  }
  throw 'Failed to stage RAM-only target script: no gadget/UDC changes'
 }
 $chk=RunAdb "-s $device shell sh $remote preflight" 7000
 if($chk.output -notmatch 'V851SE_G1_PREFLIGHT_OK'){
  Log "Target preflight refused: $($chk.output.Trim() -replace '[^A-Za-z0-9_\-]','')"
  CaptureTargetFailureTrace
  throw 'Target stock UDC/FFS/tmpfs/daemon preflight failed (no USB change)'
 }
 $preflight=$true
 Log 'Target preflight PASS: stock kernel, sole owner, tmpfs, single daemon and tools'
 # This is still read-only: exercise exact target BusyBox setsid + ash as
 # native Windows ADB would, before invoking the state-changing start mode.
 $setsidChk=RunAdb "-s $device shell /usr/bin/setsid /bin/sh $remote preflight" 8500
 Log "EXACT_STOCK_SETSID_PREFLIGHT_EXIT=$($setsidChk.code)_TOKEN_PRESENT=$($setsidChk.output -match 'V851SE_G1_PREFLIGHT_OK')"
 if($setsidChk.code -ne 0 -or $setsidChk.output -notmatch 'V851SE_G1_PREFLIGHT_OK'){
  throw 'Exact target setsid shell preflight failed: NO GADGET CHANGE'
 }
 VerifyUsbIpd
 # Launch directly through Windows ADB as a separately tracked native
 # process. Keep it alive while target arms; do NOT infer from ADB exit code.
 $targetProc=StartNativeTargetProcess
 $launched=$true
 Log 'TARGET_NATIVE_PROCESS_SUBMITTED'
 $armed=WaitForTargetArmed $targetProc
 Log "TARGET_ARMED_MARKER_OBSERVED=$armed"
 if(-not $armed){
  CaptureNativeTargetProcessDiagnostic $targetProc
  CaptureTargetFailureTrace
  throw 'Target did not acknowledge armed state after bounded marker polling: NO GO/UDC handoff'
 }
 VerifyUsbIpd
 if(-not (SendSingleGo)){throw 'Target GO token push failed: no confirmed UDC handoff'}
 Log 'SINGLE_GO_TOKEN_PUSHED_AFTER_HOST_AND_TARGET_ACK'
 $begin=[DateTime]::UtcNow
 for($n=1;$n -le 9;$n++){
  Start-Sleep -Seconds 5
  $usbipd=(usbipd.exe list | Out-String)
  $identified=@($usbipd -split "`n" | Where-Object {$_ -match '1-2\s+' -or $_ -match '18d1:d002' -or $_ -match '05ac:12a8'})
  Log "OBSERVE+$($n*5)s usbipd-target-lines=$($identified.Count) stock-present=$($usbipd -match '05ac:12a8') usb-adb-identity=$($usbipd -match '18d1:d002')"
  $ds=RunAdb 'devices' 2000
  $transport=($ds.output -split "`n" | Where-Object {$_ -match '\sdevice\s*$' -and $_ -notmatch '192\.168\.50\.100:5555'})
  Log "OBSERVE+$($n*5)s adb-cli-status=$($ds.code) candidate-usb-transport=$([bool]$transport)"
 }
 # Confirm stock only after the target timed restore window has elapsed.
 $usbEnd=(usbipd.exe list | Out-String)
 $stockReturn=($usbEnd -match '1-2\s+05ac:12a8')
 Log "End-of-trial stock USBIPD identity=$stockReturn"
 if(Port 5555){
  $c=RunAdb "connect $device" 5500
  $state=RunAdb "-s $device get-state" 4000
  if($state.output.Trim() -eq 'device'){
   Log 'TCP ADB returned after bounded trial'
   $t=RunAdb "-s $device shell cat /tmp/catplay-volatile-g1-once/log" 5000
   # Private target trace belongs only in private Windows logs.
   Add-Content -LiteralPath $log -Value "PRIVATE_TARGET_TRACE_BEGIN`n$($t.output)`nPRIVATE_TARGET_TRACE_END" -Encoding UTF8
  }
 }
} catch {Log "EXPERIMENT_STOP: $($_.Exception.Message)"}
finally{
 if($temporaryAdbd -and -not $launched -and (WlanProfile) -eq $TargetProfile){
  Log "Aborted before USB trial: temporary TCP adbd stop request=$(CgiStopTemporaryAdbd)"
 }
 $restored=RestoreHome $original
 if($restored){Set-Content -LiteralPath $marker -Value 'home wifi restored' -Encoding UTF8}
 Log "FINISHED launch_attempt=$launched target_preflight=$preflight home_wifi_restored=$restored host_guard=$started"
}
if(-not $restored){exit 3}
if(-not $preflight){exit 2}
if(-not $stockReturn){exit 4}
exit 0
