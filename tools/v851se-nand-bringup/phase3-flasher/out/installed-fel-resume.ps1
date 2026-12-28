
param([switch]$RunUnderTask)
$ErrorActionPreference='Stop'
$stage='C:\ProgramData\CatPlay\phase2-ro'
$log=Join-Path $stage 'installed-fel-resume.log'
$task='CatPlay-InstalledFelResume'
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


if ($RunUnderTask) {
    Set-Content -LiteralPath $log -Value 'START'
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
        $ver=Invoke-NativeCapture -FilePath wsl.exe -ArgumentList @('-d','Ubuntu-20.04','-u','root','--','timeout','4s','xfel','version')
        Add-Content -LiteralPath $log -Value ("VERSION rc=" + $ver.rc + ' ' + $ver.output)
        if ($ver.rc -ne 0 -or $ver.output -notmatch 'ID=0x00188600') { throw 'FEL did not answer' }

        $gp3=Invoke-NativeCapture -FilePath wsl.exe -ArgumentList @('-d','Ubuntu-20.04','-u','root','--','timeout','3s','xfel','read32','0x0709010c')
        Add-Content -LiteralPath $log -Value ("GP3 " + $gp3.output)
        if ($gp3.rc -ne 0 -or $gp3.output -ne '0x43504635') { throw 'Timed window marker unavailable' }
        $help=Invoke-NativeCapture -FilePath wsl.exe -ArgumentList @('-d','Ubuntu-20.04','-u','root','--','xfel')
        if ($help.output -notmatch '(?m)^\s*xfel\s+reset\b') { Add-Content -LiteralPath $log -Value $help.output; throw 'xfel reset command unavailable' }
        $r=Invoke-NativeCapture -FilePath wsl.exe -ArgumentList @('-d','Ubuntu-20.04','-u','root','--','timeout','5s','xfel','reset')
        Add-Content -LiteralPath $log -Value ("RESET rc=" + $r.rc + ' ' + $r.output)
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
    $action=New-ScheduledTaskAction -Execute (Get-Process -Id $PID).Path -Argument ('-NoProfile -ExecutionPolicy Bypass -File "' + $PSCommandPath + '" -RunUnderTask')
    $principal=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
    Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Force | Out-Null
    Start-ScheduledTask -TaskName $task
}
