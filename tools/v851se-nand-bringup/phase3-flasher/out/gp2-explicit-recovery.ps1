
param([switch]$RunUnderTask)
$ErrorActionPreference='Stop'
$stage='C:\ProgramData\CatPlay\phase2-ro'
$log=Join-Path $stage 'gp2-explicit-recovery.log'
$task='CatPlay-GP2RecoverVerify'
$usbipd='C:\Program Files\usbipd-win\usbipd.exe'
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

if ($RunUnderTask) {
    Add-Content -LiteralPath $log -Value 'START'
    try {
        $bus=Find-FelBusId (Get-UsbipdList)
        if ($bus -ne '2-4') { throw 'Expected dongle in FEL at 2-4' }
        $keep=Start-Process -FilePath wsl.exe -ArgumentList '-d','Ubuntu-20.04','--','sleep','90' -WindowStyle Hidden -PassThru
        Start-Sleep -Seconds 2
        if ((Get-UsbipdList) -notmatch '(?m)^\s*2-4\s+1f3a:efe8.*Attached') {
            $a=Invoke-NativeCapture -FilePath $usbipd -ArgumentList @('attach','--wsl','--busid','2-4')
            Add-Content -LiteralPath $log -Value $a.output
            if ($a.rc -ne 0) { throw 'FEL attach failed' }
        }

        for ($i=0; $i -lt 10; $i++) {
            $ver=Invoke-NativeCapture -FilePath wsl.exe -ArgumentList @('-d','Ubuntu-20.04','-u','root','--','timeout','4s','xfel','version')
            if ($ver.rc -eq 0 -and $ver.output -match 'ID=0x00188600') { break }
            Start-Sleep -Seconds 1
        }
        Add-Content -LiteralPath $log -Value ("VERSION rc=" + $ver.rc + ' ' + $ver.output)
        if ($ver.rc -ne 0 -or $ver.output -notmatch 'ID=0x00188600') { throw 'FEL did not answer' }
        $read=@('-d','Ubuntu-20.04','-u','root','--','timeout','3s','xfel','read32','0x07090108')
        $gp=Invoke-NativeCapture -FilePath wsl.exe -ArgumentList $read
        if ($gp.rc -ne 0) { throw 'GP2 could not be read' }
        Add-Content -LiteralPath $log -Value ("GP2 " + $gp.output)
        if ($gp.output -eq '0x5aa5a55a') {
            $set=Invoke-NativeCapture -FilePath wsl.exe -ArgumentList @('-d','Ubuntu-20.04','-u','root','--','timeout','3s','xfel','write32','0x07090108','0')
            $after=Invoke-NativeCapture -FilePath wsl.exe -ArgumentList $read
            if ($set.rc -ne 0 -or $after.rc -ne 0 -or $after.output -ne '0x00000000') { throw 'GP2 clear could not be verified' }
        } elseif ($gp.output -notmatch '^0x0000000[01]$') { throw 'Unexpected GP2 state, leaving FEL up' }
        Start-Sleep -Seconds 8
        $held=Invoke-NativeCapture -FilePath wsl.exe -ArgumentList @('-d','Ubuntu-20.04','-u','root','--','timeout','4s','xfel','version')
        if ($held.rc -ne 0 -or $held.output -notmatch 'ID=0x00188600') { throw 'FEL did not hold' }
        Add-Content -LiteralPath $log -Value 'FEL_HELD'
        $reset=Invoke-NativeCapture -FilePath wsl.exe -ArgumentList @('-d','Ubuntu-20.04','-u','root','--','timeout','5s','xfel','reset')
        Add-Content -LiteralPath $log -Value ("RESET rc=" + $reset.rc + ' ' + $reset.output)
        Add-Content -LiteralPath $log -Value 'DONE'
    } catch {
        Add-Content -LiteralPath $log -Value $_.Exception.Message
        exit 1
    }
} else {
    $user=(Get-CimInstance Win32_ComputerSystem).UserName
    if ($user -ne 'JLAP\fowlt') { throw 'WSL owner unavailable' }
    $existing=Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
    if ($existing -and $existing.State -eq 'Running') { throw 'Diagnostics already running' }

    $port=Open-DiagPort
    try {
        $ack=Invoke-DiagCommand -Port $port -Command REBOOT_FEL -ReplyPrefix 'OK rebooting to fel' -TimeoutSec 5
        if (-not $ack.ok) { throw 'COM4 recovery was not acknowledged' }
        Set-Content -LiteralPath $log -Value $ack.reply
    } finally { $port.Dispose() }
    for ($i=0; $i -lt 20; $i++) {
        if ((Find-FelBusId (Get-UsbipdList)) -eq '2-4') { break }
        Start-Sleep -Seconds 1
    }
    if ((Find-FelBusId (Get-UsbipdList)) -ne '2-4') { throw 'FEL did not enumerate' }
    $action=New-ScheduledTaskAction -Execute (Get-Process -Id $PID).Path -Argument ('-NoProfile -ExecutionPolicy Bypass -File "' + $PSCommandPath + '" -RunUnderTask')
    $principal=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
    Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Force | Out-Null
    Start-ScheduledTask -TaskName $task
}
