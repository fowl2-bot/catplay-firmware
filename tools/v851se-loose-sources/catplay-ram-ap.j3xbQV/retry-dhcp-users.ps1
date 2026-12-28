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
  Invoke-Diag 'SH cd /tmp/catplay-ram-ap && test ! -e /etc/passwd && test ! -e /etc/group && (trap "rm -f /etc/passwd /etc/group" EXIT; printf "root:x:0:0:root:/root:/bin/sh\n" > /etc/passwd; printf "root:x:0:\n" > /etc/group; export LD_LIBRARY_PATH=lib:/usr/lib; timeout -s TERM 60 bin/dnsmasq --user=root --group=root --keep-in-foreground --log-dhcp --conf-file=dnsmasq.conf > dnsmasq-retry.log 2>&1) </dev/null >/dev/null 2>&1 &' '^SH_END' 8
  Invoke-Diag 'STATUS' '^STATUS' 4
} finally { $p.Close() }
