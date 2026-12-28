$ErrorActionPreference = 'Stop'
$p = [System.IO.Ports.SerialPort]::new('COM4',115200)
$p.DtrEnable = $true
$p.ReadTimeout = 450
$p.WriteTimeout = 2000
function Invoke-Diag($command,$pattern,$seconds) {
    $p.DiscardInBuffer()
    $p.Write($command + "`n")
    $deadline = [DateTime]::UtcNow.AddSeconds($seconds)
    do {
        try { $line = $p.ReadLine(); Write-Output $line }
        catch [TimeoutException] { continue }
        if ($line -match $pattern) { return }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Timed out waiting for $pattern"
}
$p.Open()
try {
  Invoke-Diag 'SH ps | grep -E "[h]ostapd|[d]nsmasq"; ip addr show dev wlan0; test ! -e /etc/passwd && test ! -e /etc/group && test ! -e /tmp/catplay-ram-ap/run.conf && echo AP_TEMP_FILES_CLEAN' '^SH_END' 8
  Invoke-Diag 'STATUS' '^STATUS' 4
} finally { $p.Close() }
