$ErrorActionPreference = 'Stop'
$p = [System.IO.Ports.SerialPort]::new('COM4',115200)
$p.DtrEnable = $true
$p.ReadTimeout = 450
$p.WriteTimeout = 2000
$p.Open()
try {
    $p.DiscardInBuffer()
    $p.Write("SH p=`$(cat /run/catplay-wifi/hostapd.pid); echo HOSTAPD_PID_FILE=`$p; cat /proc/`$p/comm; ps | grep hostapd; ls -l /run/catplay-wifi /var/log; grep -c '^wpa_passphrase=' /run/catplay-wifi/hostapd.conf; cat /var/log/hostapd-join.log /var/log/hostapd-provisioned.log 2>/dev/null`n")
    $deadline = [DateTime]::UtcNow.AddSeconds(10)
    do {
        try { $line = $p.ReadLine(); Write-Output $line }
        catch [TimeoutException] { continue }
        if ($line -match '^SH_END') { break }
    } while ([DateTime]::UtcNow -lt $deadline)
} finally { $p.Close() }
