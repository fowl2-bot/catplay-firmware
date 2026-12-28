$ErrorActionPreference = 'Stop'
$p = [System.IO.Ports.SerialPort]::new('COM4', 115200)
$p.DtrEnable = $true
$p.ReadTimeout = 450
$p.WriteTimeout = 2000
$p.Open()
try {
    $p.DiscardInBuffer()
    $p.Write("SH ps; sha256sum /etc/l3b-start.sh; busybox base64 --help | head -2`n")
    $deadline = [DateTime]::UtcNow.AddSeconds(10)
    do {
        try { $line = $p.ReadLine(); Write-Output $line }
        catch [TimeoutException] { continue }
        if ($line -match '^SH_END') { break }
    } while ([DateTime]::UtcNow -lt $deadline)
    if ([DateTime]::UtcNow -ge $deadline) { throw 'Receiver inspection timed out' }
} finally { $p.Close() }
