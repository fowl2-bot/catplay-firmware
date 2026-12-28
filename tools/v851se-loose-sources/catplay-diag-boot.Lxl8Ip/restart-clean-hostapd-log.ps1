$ErrorActionPreference = 'Stop'
$p = [System.IO.Ports.SerialPort]::new('COM4', 115200)
$p.DtrEnable = $true
$p.ReadTimeout = 450
$p.WriteTimeout = 2000
function Invoke-Diag($command, $seconds) {
    $p.DiscardInBuffer()
    $p.Write($command + "`n")
    $deadline = [DateTime]::UtcNow.AddSeconds($seconds)
    do {
        try { $line = $p.ReadLine(); Write-Output $line }
        catch [TimeoutException] { continue }
        if ($line -match '^SH_END rc=0$') { return }
        if ($line -match '^SH_END rc=') { throw "Target command failed: $line" }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Timed out waiting for hostapd restart'
}
$p.Open()
try {
    Invoke-Diag 'SH set -e; p=$(cat /run/catplay-wifi/hostapd.pid); test "$(cat /proc/$p/comm)" = hostapd; kill "$p"; sleep 1; export LD_LIBRARY_PATH=/usr/lib; /usr/bin/hostapd -t /run/catplay-wifi/hostapd.conf </dev/null >/var/log/hostapd-join.log 2>&1 & echo $! > /run/catplay-wifi/hostapd.pid; sleep 2; grep AP-ENABLED /var/log/hostapd-join.log' 10
} finally { $p.Close() }
