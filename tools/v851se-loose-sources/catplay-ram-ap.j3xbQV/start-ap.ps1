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
  $cmd = 'SH cd /tmp/catplay-ram-ap && export LD_LIBRARY_PATH=lib:/usr/lib && bin/dnsmasq --test --conf-file=dnsmasq.conf && umask 077 && cat hostapd.conf > run.conf && printf "wpa_passphrase=%s\n" ' + $key + ' >> run.conf && ip addr add 192.168.50.1/24 dev wlan0 && (timeout -s TERM 110 bin/hostapd -t run.conf > hostapd.log 2>&1 & timeout -s TERM 110 bin/dnsmasq --keep-in-foreground --log-dhcp --conf-file=dnsmasq.conf > dnsmasq.log 2>&1 & wait; ip addr del 192.168.50.1/24 dev wlan0; rm -f run.conf) </dev/null >/dev/null 2>&1 &'
  Invoke-Diag $cmd '^SH_END' 7
  Start-Sleep -Seconds 2
  Invoke-Diag 'SH cd /tmp/catplay-ram-ap && tail -20 hostapd.log && tail -12 dnsmasq.log && ip addr show dev wlan0' '^SH_END' 8
} finally { $p.Close() }
