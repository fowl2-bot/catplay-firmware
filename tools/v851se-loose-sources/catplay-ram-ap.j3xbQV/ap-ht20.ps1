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
  Invoke-Diag 'STATUS' '^STATUS .*zero_nand=1' 4
  Invoke-Diag 'SH cd /tmp/catplay-ram-ap && pid=$(cat ap.pid) && test "$(cat /proc/$pid/comm)" = hostapd && umask 077 && cp run.conf before-ht.conf && sed "s/^channel=6$/channel=1/" run.conf > ht.conf && printf "ieee80211n=1\n" >> ht.conf && kill "$pid" && sleep 1 && (export LD_LIBRARY_PATH=lib:/usr/lib; bin/hostapd -t ht.conf </dev/null > join.log 2>&1 & echo $! > ap.pid) && sleep 2 && if grep AP-ENABLED join.log; then mv ht.conf run.conf; rm before-ht.conf; else cat join.log; kill "$(cat ap.pid)" 2>/dev/null; (export LD_LIBRARY_PATH=lib:/usr/lib; bin/hostapd -t run.conf </dev/null > join.log 2>&1 & echo $! > ap.pid); fi' '^SH_END' 12
} finally { $p.Close() }
