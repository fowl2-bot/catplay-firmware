<#
Phase 2C host runner: V851SE Stage-N1 RAM-preview boot test, entirely from
FEL with ZERO NAND touches.

Run elevated. The orchestration half may run from any context (including an
SSH session); every device interaction (COM4, usbipd, WSL xfel, the TCP
probe) happens inside the proven JLAP\fowlt interactive scheduled task,
re-entering this same script with -RunUnderTask, matching the pattern proven
by l3b/bt-boot/start-clean-task.ps1.

Safety rules baked in (proven host/USB constraints):
- WSL Ubuntu-20.04 belongs to the interactive Windows account JLAP\fowlt
  (not the SSH Local Service / jLap account), so WSL xfel execution always
  goes through the interactive scheduled task.
- No Windows file is ever named com1..com9; COM4 appears only as the serial
  port name of the diagnostic CDC-ACM gadget.
- .NET TcpClient sockets bind explicitly to local 10.42.0.1 (the diagnostic
  adapter has -SkipAsSource), always call GetStream() before closing, and
  omit Shutdown(Send) on the receive-only reachability probe.
- COM4 async HEARTBEAT / CATPLAY_L3B_DIAG lines are ignored; SH replies are
  read until the 'SH_END rc=' line.
- No xfel spinand command, no raw 0xff / 0x1f SPI opcodes, no raw device
  access: the boot chain is FEL -> pinned RAM helper SPL -> pinned U-Boot
  proper -> audited stage-n1-ram-preview.fit at 0x41000000.

Expected staging under C:\ProgramData\CatPlay\phase2-ro:
  phase2b-wsl.sh, phase2c-wsl.sh, parse_phase2_results.py
  pinned\sunxi-spl.bin, pinned\u-boot.bin, pinned\stage-n1-ram-preview.fit
#>
param(
    [switch]$RunUnderTask,
    [string]$StageFrom = $PSScriptRoot
)
$ErrorActionPreference = 'Stop'
$dir = 'C:\ProgramData\CatPlay\phase2-ro'
$taskName = 'CatPlay-Phase2C-WSL'
$taskLog = "$dir\phase2c-host.log"
$wslLog = "$dir\phase2c-wsl.log"
$rcFile = "$dir\phase2c-wsl.rc"
$verdictFile = "$dir\phase2c-verdict.json"
$usbipd = 'C:\Program Files\usbipd-win\usbipd.exe'
$distro = 'Ubuntu-20.04'
$wslScript = '/mnt/c/ProgramData/CatPlay/phase2-ro/phase2c-wsl.sh'
$wslStage = '/mnt/c/ProgramData/CatPlay/phase2-ro'
$pollSeconds = 900

function TLog($m) {
    Add-Content -LiteralPath $taskLog -Value ([DateTime]::UtcNow.ToString('o') + ' ' + $m) -Encoding UTF8
}

function Invoke-NativeCapture {
    param([string]$FilePath, [string[]]$ArgumentList)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $lines = & $FilePath @ArgumentList 2>&1
        $rc = $LASTEXITCODE
        $text = ((@($lines) | ForEach-Object { if ($null -ne $_) { $_.ToString() } }) -join "`n")
        return @{ rc = $rc; output = $text }
    } finally {
        $ErrorActionPreference = $prev
    }
}

function Get-UsbipdList {
    (Invoke-NativeCapture -FilePath $usbipd -ArgumentList @('list')).output
}

function Find-FelBusId {
    param([string]$List)
    if ($List -match '(?m)^\s*(\d+-\d+)\s+1f3a:efe8\b') { return $Matches[1] }
    return $null
}

function Open-DiagPort {
    # serial_helper-compatible line exchange on the diagnostic CDC-ACM port.
    param([string]$PortName = 'COM4', [int]$ReadTimeoutMs = 1500)
    $p = [System.IO.Ports.SerialPort]::new($PortName, 115200, [System.IO.Ports.Parity]::None, 8, [System.IO.Ports.StopBits]::One)
    $p.ReadTimeout = $ReadTimeoutMs
    $p.NewLine = "`n"
    $p.DtrEnable = $true
    $p.RtsEnable = $true
    $p.Open()
    return $p
}

function Invoke-DiagCommand {
    # Send one line command and read until the reply prefix, skipping the
    # async HEARTBEAT / CATPLAY_L3B_DIAG chatter lines.
    param($Port, [string]$Command, [string]$ReplyPrefix, [int]$TimeoutSec = 12)
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSec)
    $lines = New-Object System.Collections.Generic.List[string]
    $Port.WriteLine($Command)
    while ([DateTime]::UtcNow -lt $deadline) {
        $line = $null
        try { $line = $Port.ReadLine() } catch { }
        if ($null -eq $line) { continue }
        if ($line.StartsWith('HEARTBEAT ') -or $line.StartsWith('CATPLAY_L3B_DIAG ')) { continue }
        $lines.Add($line.TrimEnd("`r"))
        if ($line.StartsWith($ReplyPrefix)) {
            return @{ ok = $true; reply = $line; lines = $lines }
        }
    }
    return @{ ok = $false; reply = $null; lines = $lines }
}

function Invoke-DiagSh {
    # Read an SH reply: skip async chatter, collect SH_BEGIN .. SH_END rc=.
    param($Port, [string]$Command, [int]$TimeoutSec = 45)
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSec)
    $lines = New-Object System.Collections.Generic.List[string]
    $body = New-Object System.Collections.Generic.List[string]
    $inBody = $false
    $Port.WriteLine($Command)
    while ([DateTime]::UtcNow -lt $deadline) {
        $line = $null
        try { $line = $Port.ReadLine() } catch { }
        if ($null -eq $line) { continue }
        if ($line.StartsWith('HEARTBEAT ') -or $line.StartsWith('CATPLAY_L3B_DIAG ')) { continue }
        $lines.Add($line.TrimEnd("`r"))
        if (-not $inBody) {
            if ($line.StartsWith('SH_BEGIN')) { $inBody = $true }
        } else {
            if ($line.StartsWith('SH_END rc=')) {
                $rc = -1
                if ($line -match '^SH_END rc=(\d+)') { $rc = [int]$Matches[1] }
                return @{ ok = $true; rc = $rc; body = $body; lines = $lines }
            }
            $body.Add($line)
        }
    }
    return @{ ok = $false; rc = -1; body = $body; lines = $lines }
}

function Test-TcpReachable {
    # Bind explicitly to 10.42.0.1 (the diagnostic adapter has
    # -SkipAsSource), GetStream() before dispose, no Shutdown(Send).
    param([string]$LocalIp, [string]$TargetIp, [int]$Port, [int]$TimeoutMs = 5000)
    $client = [Net.Sockets.TcpClient]::new([Net.IPEndPoint]::new([Net.IPAddress]::Parse($LocalIp), 0))
    try {
        $connect = $client.ConnectAsync($TargetIp, $Port)
        if (-not $connect.Wait($TimeoutMs)) { return $false }
        $connect.GetAwaiter().GetResult()
        $null = $client.GetStream()
        return $true
    } finally {
        $client.Dispose()
    }
}

function Find-GadgetComPort {
    $ents = @(Get-CimInstance Win32_PnPEntity | Where-Object {
        $_.PNPDeviceID -like 'USB\VID_1D6B&PID_0104&MI_00*' -and $_.Name -match '\(COM\d+\)$'
    })
    if ($ents.Count -ge 1 -and $ents[0].Name -match '\(COM(\d+)\)$') { return $Matches[1] }
    return $null
}

function Copy-StageItem {
    param([string]$Name)
    $src = Join-Path $StageFrom $Name
    if (-not (Test-Path -LiteralPath $src)) { return }
    $dst = Join-Path $dir $Name
    $srcResolved = (Resolve-Path -LiteralPath $src).Path
    $dstResolved = $null
    if (Test-Path -LiteralPath $dst) { $dstResolved = (Resolve-Path -LiteralPath $dst).Path }
    if ($srcResolved -eq $dstResolved) { return }
    Copy-Item -LiteralPath $src -Destination $dst -Force
}

function Assert-StageFile {
    param([string]$Path, [string]$Label)
    if (-not (Test-Path -LiteralPath $Path)) { throw "Missing staged file ($Label): $Path" }
}

function Assert-FileSha256 {
    param([string]$Path, [string]$Expected, [string]$Label)
    Assert-StageFile -Path $Path -Label $Label
    $h = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($h -ne $Expected) { throw "Staged file hash mismatch ($Label): $Path expected $Expected got $h" }
}

function Invoke-Preflight {
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    Copy-StageItem 'phase2b-wsl.sh'
    Copy-StageItem 'phase2c-wsl.sh'
    Copy-StageItem 'parse_phase2_results.py'
    $srcPinned = Join-Path $StageFrom 'pinned'
    if (Test-Path -LiteralPath $srcPinned) {
        $dstPinned = Join-Path $dir 'pinned'
        $srcResolved = (Resolve-Path -LiteralPath $srcPinned).Path
        $dstResolved = $null
        if (Test-Path -LiteralPath $dstPinned) { $dstResolved = (Resolve-Path -LiteralPath $dstPinned).Path }
        if ($srcResolved -ne $dstResolved) {
            New-Item -ItemType Directory -Force -Path $dstPinned | Out-Null
            Copy-Item -Path (Join-Path $srcPinned '*') -Destination $dstPinned -Force
        }
    }
    Assert-StageFile (Join-Path $dir 'phase2c-wsl.sh') 'phase2c-wsl.sh'
    Assert-StageFile (Join-Path $dir 'parse_phase2_results.py') 'parse_phase2_results.py'
    Assert-FileSha256 (Join-Path $dir 'pinned\sunxi-spl.bin') '7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d' 'pinned RAM helper SPL (sunxi-spl.bin)'
    Assert-FileSha256 (Join-Path $dir 'pinned\u-boot.bin') 'c96ff38f2542a35c3a9a16244ddd79abd25c19501e7c841f5005bdce8e4907ec' 'pinned U-Boot proper (u-boot.bin)'
    Assert-FileSha256 (Join-Path $dir 'pinned\stage-n1-ram-preview.fit') '4fa237fc82250c793231d8adadb0880e2e861f351f7fd03eb9d41669e6cff197' 'audited Stage-N1 RAM-preview FIT'
    Write-Output 'PREFLIGHT_OK'
}

function Invoke-Outer {
    $user = (Get-CimInstance Win32_ComputerSystem).UserName
    if ($user -ne 'JLAP\fowlt') { throw 'Expected WSL-owning interactive Windows account unavailable' }
    Invoke-Preflight
    Remove-Item -LiteralPath $rcFile, $verdictFile -ErrorAction SilentlyContinue
    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($existing -and $existing.State -eq 'Running') {
        Write-Output 'RESUMING_RUNNING_TASK'
    } else {
        if ($existing) { Unregister-ScheduledTask -TaskName $taskName -Confirm:$false }
        $action = New-ScheduledTaskAction -Execute (Get-Process -Id $PID).Path -Argument ('-NoProfile -ExecutionPolicy Bypass -File "' + $PSCommandPath + '" -RunUnderTask')
        $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
        Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal | Out-Null
        Start-ScheduledTask -TaskName $taskName
    }
    Start-Sleep -Seconds 1
    $done = $false
    for ($i = 0; $i -lt $pollSeconds; $i++) {
        $state = (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue).State
        if ($state -ne 'Running') { $done = $true; break }
        Start-Sleep -Seconds 1
    }
    if ($done) {
        try {
            Write-Output ('TASK_RESULT=' + (Get-ScheduledTaskInfo -TaskName $taskName).LastTaskResult)
            if (Test-Path -LiteralPath $rcFile) { Write-Output ('RUNNER_RC=' + (Get-Content -LiteralPath $rcFile -Raw)) }
            if (Test-Path -LiteralPath $taskLog) { Write-Output '--- HOST LOG TAIL ---'; Get-Content -LiteralPath $taskLog -Tail 30 }
            if (Test-Path -LiteralPath $wslLog) { Write-Output '--- WSL LOG TAIL ---'; Get-Content -LiteralPath $wslLog -Tail 30 }
            if (Test-Path -LiteralPath $verdictFile) { Write-Output '--- VERDICT ---'; Get-Content -LiteralPath $verdictFile -Raw }
        } finally {
            Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
        }
    } else {
        Write-Output 'RUNNER_STILL_RUNNING'
        Write-Output "Task $taskName is left registered; re-run this script later to re-attach to it."
    }
}

function Invoke-TaskBody {
    # Runs as JLAP\fowlt, interactive, highest privileges.
    Remove-Item -LiteralPath $taskLog, $wslLog, $rcFile, $verdictFile -ErrorAction SilentlyContinue
    TLog 'PHASE2C_TASK_START ok=1'
    $finalRc = 0
    $keep = $null
    $port = $null
    $verifyFailed = $false
    try {
        # --- Entry: FEL directly, or REBOOT_FEL from a running RAM diag.
        $fel = Find-FelBusId (Get-UsbipdList)
        if (-not $fel) {
            $diagPort = $null
            try { $diagPort = Open-DiagPort } catch { TLog 'PHASE2C_COM4_OPEN ok=0' }
            if ($diagPort) {
                $ping = Invoke-DiagCommand -Port $diagPort -Command 'PING' -ReplyPrefix 'PONG ' -TimeoutSec 6
                if ($ping.ok) {
                    $status = Invoke-DiagCommand -Port $diagPort -Command 'STATUS' -ReplyPrefix 'STATUS ' -TimeoutSec 8
                    if (-not ($status.ok -and $status.reply -match ' ncm=1 ' -and $status.reply -match ' zero_nand=1 ')) {
                        $diagPort.Close()
                        $diagPort = $null
                        throw 'COM4 STATUS did not report zero_nand=1 ncm=1'
                    }
                    $rb = Invoke-DiagCommand -Port $diagPort -Command 'REBOOT_FEL' -ReplyPrefix 'OK rebooting to fel' -TimeoutSec 5
                    if (-not $rb.ok) { $diagPort.Close(); $diagPort = $null; throw 'REBOOT_FEL was not acknowledged' }
                    TLog 'PHASE2C_REBOOT_FEL_ACK ok=1'
                    $diagPort.Close()
                    $diagPort = $null
                    Start-Sleep -Seconds 2
                } else {
                    TLog 'PHASE2C_COM4_DIAG_ABSENT ok=0'
                    $diagPort.Close()
                    $diagPort = $null
                }
            }
            for ($i = 0; $i -lt 40; $i++) {
                $fel = Find-FelBusId (Get-UsbipdList)
                if ($fel) { break }
                Start-Sleep -Seconds 1
            }
        }
        if (-not $fel) { throw 'Neither COM4 RAM diag nor FEL 1f3a:efe8 is available' }
        TLog "PHASE2C_FEL_PRESENT ok=1 busid=$fel"
        # --- WSL keepalive, usbipd attach (or accept already-attached state).
        $keep = Start-Process -FilePath 'wsl.exe' -ArgumentList '-d', $distro, '--', 'sleep', '600' -WindowStyle Hidden -PassThru
        Start-Sleep -Seconds 2
        $list = Get-UsbipdList
        if ($list -match ('(?m)^\s*' + $fel + '\s+1f3a:efe8.*Attached')) {
            TLog 'PHASE2C_USBIP_ALREADY_ATTACHED ok=1'
        } else {
            $att = Invoke-NativeCapture -FilePath $usbipd -ArgumentList @('attach', '--wsl', '--busid', $fel)
            if ($att.rc -ne 0) {
                TLog ("PHASE2C_USBIP_ATTACH_FAILED rc={0} out={1}" -f $att.rc, ($att.output -replace "`r?`n", ' '))
                throw 'usbipd attach to WSL failed'
            }
            TLog 'PHASE2C_USBIP_ATTACHED ok=1'
        }
        # --- Dispatch the RAM boot: pinned helper SPL, pinned proper, audited
        # stage-n1-ram-preview.fit at 0x41000000. ZERO NAND touches.
        $wslRes = Invoke-NativeCapture -FilePath 'wsl.exe' -ArgumentList @('-d', $distro, '-u', 'root', '--', 'bash', $wslScript)
        $wslOut = $wslRes.output
        $wslRc = $wslRes.rc
        if ($wslOut) { Add-Content -LiteralPath $taskLog -Value $wslOut -Encoding UTF8 }
        if (Test-Path -LiteralPath $wslLog) {
            Add-Content -LiteralPath $taskLog -Value (Get-Content -LiteralPath $wslLog) -Encoding UTF8
        }
        TLog "PHASE2C_WSL_RC rc=$wslRc"
        Set-Content -LiteralPath $rcFile -Value $wslRc -Encoding ASCII
        if ($wslRc -ne 0) { throw "phase2c-wsl.sh failed rc=$wslRc" }
        if ($keep -and -not $keep.HasExited) {
            try { Stop-Process -Id $keep.Id -Force -ErrorAction SilentlyContinue } catch { }
            $keep = $null
        }
        # --- Wait for the diagnostic gadget (USB 1d6b:0104 NCM function).
        $adapter = $null
        for ($i = 0; $i -lt 120; $i++) {
            $adapter = @(Get-CimInstance Win32_NetworkAdapter | Where-Object {
                $_.PNPDeviceID -like 'USB\VID_1D6B&PID_0104&MI_02*' -and $_.NetConnectionStatus -eq 2 })
            if ($adapter.Count -eq 1) { break }
            Start-Sleep -Seconds 1
        }
        if ($adapter.Count -ne 1) { TLog 'PHASE2C_GADGET_ADAPTER ok=0'; throw 'diagnostic USB-NCM adapter did not enumerate' }
        TLog ('PHASE2C_GADGET_ADAPTER ok=1 name="{0}"' -f $adapter[0].NetConnectionID)
        # --- Local test address 10.42.0.1/24 on the NCM adapter.
        $idx = $adapter[0].InterfaceIndex
        $addr = Get-NetIPAddress -InterfaceIndex $idx -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            Where-Object { $_.IPAddress -eq '10.42.0.1' -and $_.PrefixLength -eq 24 }
        if (-not $addr) {
            New-NetIPAddress -InterfaceIndex $idx -IPAddress 10.42.0.1 -PrefixLength 24 | Out-Null
            TLog 'PHASE2C_LOCAL_ADDR ok=1 assigned=1'
        } else {
            TLog 'PHASE2C_LOCAL_ADDR ok=1 assigned=0'
        }
        # --- ACM COM port of the composite gadget (COM4 on the fixture).
        $comNum = $null
        for ($i = 0; $i -lt 60; $i++) {
            $comNum = Find-GadgetComPort
            if ($comNum) { break }
            Start-Sleep -Seconds 1
        }
        if (-not $comNum) { TLog 'PHASE2C_COM4_PORT ok=0'; throw 'ACM COM port did not appear' }
        TLog "PHASE2C_COM4_PORT ok=1 port=COM$comNum"
        $port = Open-DiagPort -PortName "COM$comNum"
        # PING
        $ping = Invoke-DiagCommand -Port $port -Command 'PING' -ReplyPrefix 'PONG ' -TimeoutSec 10
        $pingNcm = 0
        if ($ping.ok -and $ping.reply -match ' ncm=(\d+)') { $pingNcm = [int]$Matches[1] }
        if ($ping.ok -and $pingNcm -eq 1) {
            TLog 'PHASE2C_PING ok=1 ncm=1'
        } else {
            TLog ('PHASE2C_PING ok=0 reply={0}' -f $ping.reply)
            $verifyFailed = $true
        }
        # STATUS (zero_nand=1 ncm=1)
        $status = Invoke-DiagCommand -Port $port -Command 'STATUS' -ReplyPrefix 'STATUS ' -TimeoutSec 10
        $stNcm = 0
        $stZero = 0
        if ($status.ok) {
            if ($status.reply -match ' ncm=(\d+)') { $stNcm = [int]$Matches[1] }
            if ($status.reply -match ' zero_nand=(\d+)') { $stZero = [int]$Matches[1] }
        }
        if ($status.ok -and $stNcm -eq 1 -and $stZero -eq 1) {
            TLog 'PHASE2C_STATUS ok=1 ncm=1 zero_nand=1'
        } else {
            TLog ('PHASE2C_STATUS ok=0 reply={0}' -f $status.reply)
            $verifyFailed = $true
        }
        # WDT
        $wdt = Invoke-DiagCommand -Port $port -Command 'WDT' -ReplyPrefix 'WDT_END' -TimeoutSec 12
        if ($wdt.ok) { TLog "PHASE2C_WDT ok=1 lines=$($wdt.lines.Count)" }
        else { TLog 'PHASE2C_WDT ok=0'; $verifyFailed = $true }
        # MEM
        $mem = Invoke-DiagCommand -Port $port -Command 'MEM' -ReplyPrefix 'MEM_END' -TimeoutSec 12
        if ($mem.ok) { TLog "PHASE2C_MEM ok=1 lines=$($mem.lines.Count)" }
        else { TLog 'PHASE2C_MEM ok=0'; $verifyFailed = $true }
        # SH ls /dev/mtd* (must report absent; listing any device node fails)
        $sh = Invoke-DiagSh -Port $port -Command 'SH ls /dev/mtd*' -TimeoutSec 40
        $mtdListed = 0
        foreach ($l in $sh.body) { if ($l -match 'mtd(block|ro)?[0-9]') { $mtdListed = 1; break } }
        $firstBody = ''
        if ($sh.body.Count -gt 0) { $firstBody = $sh.body[0] }
        if ($sh.ok -and $mtdListed -eq 0) {
            TLog ('PHASE2C_SH_LS_MTD ok=1 rc={0} mtd_listed=0 first="{1}"' -f $sh.rc, $firstBody)
        } else {
            TLog ('PHASE2C_SH_LS_MTD ok=0 rc={0} mtd_listed={1}' -f $sh.rc, $mtdListed)
            $verifyFailed = $true
        }
        $port.Close()
        $port = $null
        # TCP 10.42.0.1 -> 10.42.0.2 (the Stage-N1 recovery receiver port).
        $tcpOk = $false
        try { $tcpOk = Test-TcpReachable -LocalIp '10.42.0.1' -TargetIp '10.42.0.2' -Port 9001 -TimeoutMs 5000 } catch { }
        if ($tcpOk) { TLog 'PHASE2C_TCP_REACHABLE ok=1 target=10.42.0.2:9001' }
        else { TLog 'PHASE2C_TCP_REACHABLE ok=0'; $verifyFailed = $true }
        TLog 'PHASE2C_DONE ok=1'
        if ($verifyFailed) { $finalRc = 6 }
    } catch {
        TLog ('PHASE2C_TASK_ERROR msg={0}' -f $_.Exception.Message)
        if (-not (Test-Path -LiteralPath $rcFile)) { Set-Content -LiteralPath $rcFile -Value 9 -Encoding ASCII }
        $finalRc = 9
    } finally {
        if ($port) { try { $port.Close() } catch { } }
        if ($keep -and -not $keep.HasExited) {
            try { Stop-Process -Id $keep.Id -Force -ErrorAction SilentlyContinue } catch { }
        }
    }
    # --- Parse the merged transcript into the phase2c verdict JSON.
    try {
        $parseRes = Invoke-NativeCapture -FilePath 'wsl.exe' -ArgumentList @('-d', $distro, '-u', 'root', '--', 'python3', "$wslStage/parse_phase2_results.py", 'phase2c', '--log', "$wslStage/phase2c-host.log", '--out', "$wslStage/phase2c-verdict.json")
        $parseOut = $parseRes.output
        $parseRc = $parseRes.rc
        TLog "PHASE2C_PARSE_RC rc=$parseRc"
        if ($parseOut) { Add-Content -LiteralPath $taskLog -Value $parseOut -Encoding UTF8 }
    } catch {
        TLog ('PHASE2C_PARSE_ERROR msg={0}' -f $_.Exception.Message)
    }
    if (Test-Path -LiteralPath $verdictFile) {
        Write-Output '--- PHASE2C VERDICT ---'
        Get-Content -LiteralPath $verdictFile -Raw
    }
    exit $finalRc
}

if ($RunUnderTask) {
    Invoke-TaskBody
} else {
    Invoke-Outer
}
