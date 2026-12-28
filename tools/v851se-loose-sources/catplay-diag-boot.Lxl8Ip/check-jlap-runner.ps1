$ErrorActionPreference = 'Stop'
$dir='C:\ProgramData\CatPlay\diag-clean-6614860e'
$user=(Get-CimInstance Win32_ComputerSystem).UserName
if ($user -ne 'JLAP\fowlt') { throw 'Expected WSL-owning interactive Windows account unavailable' }
$task='CatPlay-284-VerifyDiagRunner'
if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { throw 'Task name already in use' }
$check = @'
$ErrorActionPreference='Stop'
$dir='C:\ProgramData\CatPlay\diag-clean-6614860e'
wsl.exe -d Ubuntu-20.04 -u root -- bash -n /mnt/c/ProgramData/CatPlay/diag-clean-6614860e/l3b-boot.sh *> "$dir\runner-preflight.log"
$rc=$LASTEXITCODE
if ($rc -ne 0) { exit $rc }
Add-Content "$dir\runner-preflight.log" 'BASH_SYNTAX_OK'
$devices = (& 'C:\Program Files\usbipd-win\usbipd.exe' list) -join "`n"
if ($devices -match '(?m)^\s*2-4\s+1f3a:efe8\b') { exit 9 }
pwsh -NoProfile -File "$dir\run-l3b-wsl.ps1"
$rc=$LASTEXITCODE
Add-Content "$dir\runner-preflight.log" "WRAPPER_RC=$rc"
exit $rc
'@
$path=Join-Path $dir 'runner-preflight.ps1'
Set-Content -LiteralPath $path -Value $check
$action=New-ScheduledTaskAction -Execute (Get-Process -Id $PID).Path -Argument ('-NoProfile -File "'+$path+'"')
$principal=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal | Out-Null
try {
    Start-ScheduledTask -TaskName $task
    Start-Sleep -Seconds 2
    for ($i=0; $i -lt 18 -and (Get-ScheduledTask -TaskName $task).State -eq 'Running'; $i++) { Start-Sleep -Seconds 1 }
    if ((Get-ScheduledTask -TaskName $task).State -eq 'Running') { Stop-ScheduledTask -TaskName $task; throw 'Host runner preflight timed out' }
    Get-ScheduledTaskInfo -TaskName $task | Select-Object -ExpandProperty LastTaskResult
    Get-Content -LiteralPath "$dir\runner-preflight.log"
    if (Test-Path "$dir\run-l3b-wsl.log") { Get-Content -LiteralPath "$dir\run-l3b-wsl.log" | Select-String 'EXPECTED_FEL_ABSENT|ATTACHING|RUNNING_L3B_BOOT' }
} finally { Unregister-ScheduledTask -TaskName $task -Confirm:$false }
