$ErrorActionPreference = 'Stop'
$p = [System.IO.Ports.SerialPort]::new('COM4', 115200)
$p.DtrEnable = $true
$p.ReadTimeout = 450
$p.WriteTimeout = 2000
function Invoke-Diag($command, $pattern, $seconds) {
    if ($command.Length -gt 950) { throw "Diagnostic command too long: $($command.Length)" }
    $p.DiscardInBuffer()
    $p.Write($command + "`n")
    $deadline = [DateTime]::UtcNow.AddSeconds($seconds)
    do {
        try { $line = $p.ReadLine(); Write-Output $line }
        catch [TimeoutException] { continue }
        if ($line -match $pattern) { return }
        if ($line -match '^SH_END rc=[1-9]') { throw "Target command failed: $line" }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Timed out waiting for $pattern"
}
$p.Open()
try {
    Invoke-Diag 'STATUS' '^STATUS .*udc_state=configured .*ncm=1 .*zero_nand=1' 4
    Invoke-Diag 'SH set -e; d=/sys/bus/sdio/drivers/aicwf_sdio; n=mmc0:6721:1; test -L "$d/$n"; test -w "$d/unbind"; test -w "$d/bind"; p=$(cat /run/catplay-wifi/hostapd.pid); test "$(cat /proc/$p/comm)" = hostapd; kill "$p"; sleep 1; echo "$n" > "$d/unbind"; echo "$n" > "$d/bind"; test -d /sys/class/net/wlan0; echo WLAN_REBOUND' '^SH_END rc=0$' 24
    Invoke-Diag 'SH set -e; export LD_LIBRARY_PATH=/usr/lib; ip addr replace 192.168.50.1/24 dev wlan0; /usr/bin/hostapd -B -P /run/catplay-wifi/hostapd.pid -f /var/log/hostapd-rebind.log /run/catplay-wifi/hostapd.conf; sleep 2; grep AP-ENABLED /var/log/hostapd-rebind.log; cat /sys/class/net/wlan0/address; netstat -lnu 2>/dev/null | grep ":67 "; echo CLEAN_AP_RESTARTED' '^SH_END rc=0$' 12
    Invoke-Diag 'STATUS' '^STATUS .*udc_state=configured .*ncm=1 .*zero_nand=1' 4
} finally { $p.Close() }
