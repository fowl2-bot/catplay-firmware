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
$encoded = [Console]::In.ReadToEnd()
$bytes = [Convert]::FromBase64String($encoded)
$hash = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes))
if ($hash -ne 'CE5F16DC312CB6F53B4C4B75AF9346A93AEFFCC52FA2FFB53A1BEC2A9B01F131') { throw 'Transfer archive hash mismatch' }
$p.Open()
try {
    Invoke-Diag 'STATUS' '^STATUS .*udc_state=configured .*ncm=1 .*zero_nand=1' 4
    $mountOutput = @(Invoke-Diag 'SH test -d /sys/class/net/wlan0 && mkdir /tmp/catplay-ram-ap && mount -t tmpfs -o size=4m,mode=0700 tmpfs /tmp/catplay-ram-ap && echo AP_TMPFS_READY' '^SH_END' 7)
    $mountOutput | Write-Output
    if (-not ($mountOutput -match '^AP_TMPFS_READY')) { throw 'Wi-Fi interface or scratch mount unavailable' }
    $tcp = [Net.Sockets.TcpClient]::new()
    try {
        $tcp.Connect('10.42.0.2',9001)
        $tcp.Client.SendTimeout = 5000
        $tcp.GetStream().Write($bytes,0,$bytes.Length)
        $tcp.Client.Shutdown([Net.Sockets.SocketShutdown]::Send)
    } finally { $tcp.Dispose() }
    Invoke-Diag 'SH cd /tmp/catplay-ram-ap && sha256sum payload.tar.gz && tar -xzf payload.tar.gz && LD_LIBRARY_PATH=lib:/usr/lib bin/hostapd -v && LD_LIBRARY_PATH=lib:/usr/lib bin/dnsmasq --test --conf-file=dnsmasq.conf' '^SH_END' 12
} finally { $p.Close() }
