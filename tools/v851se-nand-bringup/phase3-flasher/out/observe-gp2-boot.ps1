param([switch]$WarmReboot)
$ErrorActionPreference='Stop'
$root='C:\ProgramData\CatPlay\phase2-ro'
$exe='C:\Program Files\usbipd-win\usbipd.exe'
$log=Join-Path $root $(if ($WarmReboot) {'gp2-warm-boot.log'} else {'gp2-cold-boot.log'})
$started=[DateTime]::UtcNow
function Evidence($text) {
    $row='{0:o} {1:F3}s {2}' -f [DateTime]::UtcNow,([DateTime]::UtcNow-$started).TotalSeconds,$text
    Add-Content -LiteralPath $log -Value $row
    Write-Output $row
}
Set-Content -LiteralPath $log -Value ''
Evidence 'WATCHING_USB_2-4'
if ($WarmReboot) {
    & (Join-Path $root 'phase3-live.ps1') -Action read -Command 'sync; ( sleep 2; reboot -f ) </dev/null >/dev/null 2>&1 &'
    Evidence 'WARM_REBOOT_REQUESTED'
}
$previous=''
$disconnected=$false
$until=[DateTime]::UtcNow.AddSeconds(190)
while ([DateTime]::UtcNow -lt $until) {
    $mode='absent'
    foreach ($line in (& $exe list 2>$null)) {
        if ($line -match '^\s*2-4\s+1f3a:efe8\s') { $mode='fel'; break }
        if ($line -match '^\s*2-4\s+1d6b:0104\s') { $mode='catplay'; break }
    }
    if ($mode -ne $previous) { Evidence "USB_MODE=$mode"; $previous=$mode }
    if ($mode -eq 'absent') { $disconnected=$true }
    if ($disconnected -and $mode -eq 'catplay') {
        Start-Sleep -Seconds 3
        & (Join-Path $root 'phase3-live.ps1') -Action status -Command STATUS |
            ForEach-Object { Add-Content -LiteralPath $log -Value $_; Write-Output $_ }
        Evidence 'BOOT_COMPLETE'
        exit 0
    }
    Start-Sleep -Milliseconds 200
}
throw 'Timed out waiting for disconnect and COM4 return'
