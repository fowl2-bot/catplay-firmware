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
$key = [Console]::In.ReadToEnd().Trim()
if ($key -notmatch '^[0-9a-f]{24}$') { throw 'Invalid ephemeral AP passphrase' }
$p.Open()
try {
  Invoke-Diag 'STATUS' '^STATUS .*udc_state=configured .*ncm=1 .*zero_nand=1' 4
  $cmd = 'SH cd /tmp/catplay-ram-ap && test ! -e ap.pid && test ! -e /etc/passwd && test ! -e /etc/group && export LD_LIBRARY_PATH=lib:/usr/lib && umask 077 && cat hostapd.conf > run.conf && printf "wpa_passphrase=%s\n" ' + $key + ' >> run.conf && ip addr add 192.168.50.1/24 dev wlan0 && bin/hostapd -B -P ap.pid -f hostapd-live.log run.conf && (trap "rm -f /etc/passwd /etc/group" EXIT; printf "root:x:0:0:root:/root:/bin/sh\n" > /etc/passwd; printf "root:x:0:\n" > /etc/group; bin/dnsmasq --user=root --group=root --conf-file=dnsmasq.conf --log-facility=/tmp/catplay-ram-ap/dnsmasq-live.log)'
  if ($cmd.Length -ge 1023) { throw 'Diagnostic command exceeds serial limit' }
  Invoke-Diag $cmd '^SH_END' 12
  Invoke-Diag 'SH cd /tmp/catplay-ram-ap && cat hostapd-live.log dnsmasq-live.log && echo BSSID && cat /sys/class/net/wlan0/address && ip addr show dev wlan0 && grep :0043 /proc/net/udp' '^SH_END' 8
  Invoke-Diag 'STATUS' '^STATUS .*udc_state=configured .*ncm=1 .*zero_nand=1' 4
} finally { $p.Close() }
