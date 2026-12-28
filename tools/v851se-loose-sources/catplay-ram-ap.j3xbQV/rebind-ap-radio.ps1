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
  Invoke-Diag 'SH cd /tmp/catplay-ram-ap && d=/sys/bus/sdio/drivers/aicwf_sdio && n=mmc0:6721:1 && test -L "$d/$n" && test -w "$d/unbind" && test -w "$d/bind" && p=$(cat ap.pid) && test "$(cat /proc/$p/comm)" = hostapd && kill "$p" && sleep 1 && echo "$n" > "$d/unbind" && echo "$n" > "$d/bind"; test -d /sys/class/net/wlan0 && echo WLAN_PRESENT' '^SH_END' 24
  Invoke-Diag 'SH cd /tmp/catplay-ram-ap && test -d /sys/class/net/wlan0 && ip addr replace 192.168.50.1/24 dev wlan0 && (export LD_LIBRARY_PATH=lib:/usr/lib; bin/hostapd -t run.conf </dev/null > join.log 2>&1 & echo $! > ap.pid) && sleep 2 && grep AP-ENABLED join.log' '^SH_END' 10
  Invoke-Diag 'STATUS' '^STATUS .*zero_nand=1' 4
} finally { $p.Close() }
