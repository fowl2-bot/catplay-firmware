<#
Phase 2B host runner: V851SE FEL / BootROM / WDT-in-FEL proof.

Run elevated. The orchestration half may run from any context (including an
SSH session); every device interaction (COM4, usbipd, WSL xfel) happens
inside the proven JLAP\fowlt interactive scheduled task, re-entering this
same script with -RunUnderTask. This matches the interactive scheduled-task
pattern proven by l3b/bt-boot/start-clean-task.ps1.

Safety rules baked in (proven host/USB constraints):
- WSL Ubuntu-20.04 belongs to the interactive Windows account JLAP\fowlt
  (not the SSH Local Service / jLap account), so WSL xfel execution always
  goes through the interactive scheduled task.
- No Windows file is ever named com1..com9; COM4 appears only as the serial
  port name of the diagnostic CDC-ACM gadget.
- COM4 async HEARTBEAT / CATPLAY_L3B_DIAG lines are ignored; command replies
  are matched by prefix, and SH replies are read until 'SH_END rc='.
- No xfel spinand command and no raw 0xff / 0x1f SPI opcodes; the FEL-mode
  SPI-NAND cross-check uses only spinand-reader/fel_spinand_probe_xfel.py
  with its bundled out/fel_spinand_probe_sram.bin payload.

Expected staging under C:\ProgramData\CatPlay\phase2-ro:
  phase2b-wsl.sh, phase2c-wsl.sh, parse_phase2_results.py
  spl-fel-window\{probe-brom-and-wdt.sh, fel-catch-disarm.sh, out\SHA256SUMS,
                  out\sunxi-spl-wdt-fel-probe.bin,
                  out\sunxi-spl-wdt-fel-probe-entry-0x20.bin}
  spinand-reader\{fel_spinand_probe_xfel.py, out\fel_spinand_probe_sram.bin}
#>
param(
    [switch]$RunUnderTask,
    [string]$StageFrom = $PSScriptRoot
)
$ErrorActionPreference = 'Stop'
$dir = 'C:\ProgramData\CatPlay\phase2-ro'
$taskName = 'CatPlay-Phase2B-WSL'
$taskLog = "$dir\phase2b-task.log"
$wslLog = "$dir\phase2b-wsl.log"
$rcFile = "$dir\phase2b-wsl.rc"
$verdictFile = "$dir\phase2b-verdict.json"
$usbipd = 'C:\Program Files\usbipd-win\usbipd.exe'
$distro = 'Ubuntu-20.04'
$wslScript = '/mnt/c/ProgramData/CatPlay/phase2-ro/phase2b-wsl.sh'
$pollSeconds = 600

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
    Assert-StageFile (Join-Path $dir 'phase2b-wsl.sh') 'phase2b-wsl.sh'
    Assert-StageFile (Join-Path $dir 'parse_phase2_results.py') 'parse_phase2_results.py'
    Assert-StageFile (Join-Path $dir 'spl-fel-window\probe-brom-and-wdt.sh') 'probe-brom-and-wdt.sh'
    Assert-StageFile (Join-Path $dir 'spl-fel-window\fel-catch-disarm.sh') 'fel-catch-disarm.sh'
    Assert-StageFile (Join-Path $dir 'spl-fel-window\out\SHA256SUMS') 'spl-fel-window out checksums'
    Assert-StageFile (Join-Path $dir 'spinand-reader\fel_spinand_probe_xfel.py') 'fel_spinand_probe_xfel.py'
    Assert-FileSha256 (Join-Path $dir 'spl-fel-window\out\sunxi-spl-wdt-fel-probe.bin') 'bec7abd722c6bef701857ad56f93839670ff506288b6d1cb39f3fb5c48ef697a' 'WDT FEL probe SPL (default)'
    Assert-FileSha256 (Join-Path $dir 'spl-fel-window\out\sunxi-spl-wdt-fel-probe-entry-0x20.bin') '8d903b906c665dd23628ad7980005bafd722b94bece02c6ea9242578aae2822d' 'WDT FEL probe SPL (entry-0x20)'
    Assert-FileSha256 (Join-Path $dir 'spinand-reader\out\fel_spinand_probe_sram.bin') '7d485acceeed69c918ec508a890f2542eb97383b5acda35c5f48f703d6e6d313' 'FEL SPI-NAND probe payload'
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
            if (Test-Path -LiteralPath $taskLog) { Write-Output '--- TASK LOG TAIL ---'; Get-Content -LiteralPath $taskLog -Tail 30 }
            if (Test-Path -LiteralPath $wslLog) { Write-Output '--- WSL LOG TAIL ---'; Get-Content -LiteralPath $wslLog -Tail 40 }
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
    TLog 'PHASE2B_TASK_START ok=1'
    $finalRc = 0
    $keep = $null
    $reattach = $null
    $port = $null
    try {
        # --- COM4 pre-check on the running RAM diag, then REBOOT_FEL.
        $diagUp = $false
        try { $port = Open-DiagPort } catch { TLog 'PHASE2B_COM4_OPEN ok=0' }
        if ($port) {
            $ping = Invoke-DiagCommand -Port $port -Command 'PING' -ReplyPrefix 'PONG ' -TimeoutSec 6
            if ($ping.ok) {
                $status = Invoke-DiagCommand -Port $port -Command 'STATUS' -ReplyPrefix 'STATUS ' -TimeoutSec 8
                if (-not ($status.ok -and $status.reply -match ' ncm=1 ' -and $status.reply -match ' zero_nand=1 ')) {
                    TLog ('PHASE2B_COM4_STATUS_UNEXPECTED ok=0 reply={0}' -f $status.reply)
                    $port.Close()
                    $port = $null
                    throw 'COM4 STATUS did not report zero_nand=1 ncm=1'
                }
                TLog 'PHASE2B_COM4_STATUS ok=1'
                $rb = Invoke-DiagCommand -Port $port -Command 'REBOOT_FEL' -ReplyPrefix 'OK rebooting to fel' -TimeoutSec 5
                if (-not $rb.ok) { $port.Close(); $port = $null; throw 'REBOOT_FEL was not acknowledged' }
                TLog 'PHASE2B_REBOOT_FEL_ACK ok=1'
                $port.Close()
                $port = $null
                $diagUp = $true
                Start-Sleep -Seconds 2
            } else {
                TLog 'PHASE2B_COM4_DIAG_ABSENT ok=0'
                $port.Close()
                $port = $null
            }
        }
        # --- Poll for the FEL device 1f3a:efe8.
        $fel = $null
        for ($i = 0; $i -lt 40; $i++) {
            $fel = Find-FelBusId (Get-UsbipdList)
            if ($fel) { break }
            Start-Sleep -Seconds 1
        }
        if (-not $fel) {
            if ($diagUp) { throw 'FEL did not enumerate after REBOOT_FEL' }
            throw 'Neither COM4 RAM diag nor FEL 1f3a:efe8 is available'
        }
        TLog "PHASE2B_FEL_PRESENT ok=1 busid=$fel"
        # --- WSL keepalive, usbipd attach (or accept already-attached state).
        $keep = Start-Process -FilePath 'wsl.exe' -ArgumentList '-d', $distro, '--', 'sleep', '600' -WindowStyle Hidden -PassThru
        Start-Sleep -Seconds 2
        $list = Get-UsbipdList
        if ($list -match ('(?m)^\s*' + $fel + '\s+1f3a:efe8.*Attached')) {
            TLog 'PHASE2B_USBIP_ALREADY_ATTACHED ok=1'
        } else {
            $att = Invoke-NativeCapture -FilePath $usbipd -ArgumentList @('attach', '--wsl', '--busid', $fel)
            if ($att.rc -ne 0) {
                TLog ("PHASE2B_USBIP_ATTACH_FAILED rc={0} out={1}" -f $att.rc, ($att.output -replace "`r?`n", ' '))
                throw 'usbipd attach to WSL failed'
            }
            TLog 'PHASE2B_USBIP_ATTACHED ok=1'
        }
        # --- Background re-attach watcher: each WDT reset re-enumerates the
        # FEL device, and WSL passthrough must be regained quickly.
        $reattach = Start-Job -ScriptBlock {
            param($exe)
            $ErrorActionPreference = 'Continue'
            $end = (Get-Date).AddSeconds(900)
            while ((Get-Date) -lt $end) {
                $l = (@(& $exe list 2>&1) | ForEach-Object { $_.ToString() }) -join "`n"
                $bus = $null
                if ($l -match '(?m)^\s*(\d+-\d+)\s+1f3a:efe8\b') { $bus = $Matches[1] }
                if ($bus -and -not ($l -match ('(?m)^\s*' + $bus + '\s+1f3a:efe8.*Attached'))) {
                    & $exe attach --wsl --busid $bus 2>&1 | Out-Null
                }
                Start-Sleep -Milliseconds 250
            }
        } -ArgumentList $usbipd
        TLog 'PHASE2B_REATTACH_WATCHER_STARTED ok=1'
        # --- Run the WSL proof script (it self-logs to phase2b-wsl.log and
        # writes phase2b-verdict.json via parse_phase2_results.py).
        $wslRes = Invoke-NativeCapture -FilePath 'wsl.exe' -ArgumentList @('-d', $distro, '-u', 'root', '--', 'bash', $wslScript)
        $wslOut = $wslRes.output
        $wslRc = $wslRes.rc
        if ($wslOut) { Add-Content -LiteralPath $taskLog -Value $wslOut -Encoding UTF8 }
        TLog "PHASE2B_WSL_RC rc=$wslRc"
        Set-Content -LiteralPath $rcFile -Value $wslRc -Encoding ASCII
        $finalRc = $wslRc
        TLog 'PHASE2B_TASK_DONE ok=1'
    } catch {
        TLog ('PHASE2B_TASK_ERROR msg={0}' -f $_.Exception.Message)
        if (-not (Test-Path -LiteralPath $rcFile)) { Set-Content -LiteralPath $rcFile -Value 9 -Encoding ASCII }
        $finalRc = 9
    } finally {
        if ($port) { try { $port.Close() } catch { } }
        if ($reattach) {
            Stop-Job -Job $reattach -ErrorAction SilentlyContinue
            Remove-Job -Job $reattach -Force -ErrorAction SilentlyContinue
        }
        if ($keep -and -not $keep.HasExited) {
            try { Stop-Process -Id $keep.Id -Force -ErrorAction SilentlyContinue } catch { }
        }
    }
    if (Test-Path -LiteralPath $verdictFile) {
        Write-Output '--- PHASE2B VERDICT ---'
        Get-Content -LiteralPath $verdictFile -Raw
    }
    exit $finalRc
}

if ($RunUnderTask) {
    Invoke-TaskBody
} else {
    Invoke-Outer
}
