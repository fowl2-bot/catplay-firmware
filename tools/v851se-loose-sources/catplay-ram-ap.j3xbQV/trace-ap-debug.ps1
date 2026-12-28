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
  Invoke-Diag 'STATUS' '^STATUS .*udc_state=configured .*ncm=1 .*zero_nand=1' 4
  Invoke-Diag 'SH cd /tmp/catplay-ram-ap && pid=$(cat ap.pid) && test "$(cat /proc/$pid/comm)" = hostapd && kill "$pid" && sleep 1 && (export LD_LIBRARY_PATH=lib:/usr/lib; bin/hostapd -d -t run.conf </dev/null > join.log 2>&1 & echo $! > ap.pid) && sleep 1 && grep AP-ENABLED join.log' '^SH_END' 10
} finally { $p.Close() }
