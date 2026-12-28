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
  Invoke-Diag 'SH cd /tmp/catplay-ram-ap && test -s ap.pid && pid=$(cat ap.pid) && test "$(cat /proc/$pid/comm)" = hostapd && umask 077 && cp run.conf old.conf && cat hostapd.conf > next.conf && printf "wpa_passphrase=<REDACTED-TEST-PSK>\n" >> next.conf && kill "$pid" && sleep 1 && mv next.conf run.conf && export LD_LIBRARY_PATH=lib:/usr/lib && if bin/hostapd -B -P ap.pid run.conf; then rm -f old.conf; echo PASSWORD_APPLIED; else mv old.conf run.conf; bin/hostapd -B -P ap.pid run.conf; echo PASSWORD_ROLLED_BACK; fi' '^SH_END' 12
  Invoke-Diag 'SH cd /tmp/catplay-ram-ap && test "$(cat /proc/$(cat ap.pid)/comm)" = hostapd && grep -qx wpa_passphrase=<REDACTED-TEST-PSK> run.conf && echo PASSWORD_VERIFIED && ip addr show dev wlan0 && grep :0043 /proc/net/udp' '^SH_END' 8
  Invoke-Diag 'STATUS' '^STATUS .*udc_state=configured .*ncm=1 .*zero_nand=1' 4
} finally { $p.Close() }
