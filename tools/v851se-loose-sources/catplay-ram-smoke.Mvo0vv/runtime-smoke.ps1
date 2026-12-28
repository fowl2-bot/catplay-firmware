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
    Invoke-Diag 'STATUS' '^STATUS .*udc=musb-hdrc.2.auto .*udc_state=configured .*zero_nand=1' 4
    $command = @'
SH test -c /dev/i2c-0 && test -x /usr/bin/catplay_c2a && test ! -c /dev/mtd0 && test ! -c /dev/mtd0ro && umask 077 && mkdir /tmp/catplay-issue283-run && cd /tmp/catplay-issue283-run && mkdir state && printf '%b' 'debug = true\npersist_dir = "/tmp/catplay-issue283-run/state"\n\n[bluetooth]\ndevice = "hci0"\nenabled = false\nname = "CatPlay RAM smoke"\n\n[gadget]\nenabled = false\npinned = false\nudc_car = "musb-hdrc.2.auto"\n\n[mfi]\nselftest = true\n\n[mfi.i2c]\nbus_offset = 0\ndev_addr = 16\ntimeout_ms = 1000\n\n[mfi.server]\nbind = "127.0.0.1:9000"\nenabled = false\n\n[wifi]\ndevice = "wlan0"\nenabled = false\n\n[wifi_network]\npassword = ""\nssid = "CatPlay-RAM-smoke"\nwpa = true\n' > c2a.toml && RUST_LOG=info /bin/busybox timeout -s TERM 8 /usr/bin/catplay_c2a; r=$?; echo SMOKE_RC=$r; ls -l state; df /tmp; grep -E 'MemAvailable|MemFree' /proc/meminfo
'@

    Invoke-Diag $command '^SH_END' 24
    Invoke-Diag 'STATUS' '^STATUS .*udc=musb-hdrc.2.auto .*udc_state=configured .*zero_nand=1' 4
}
finally { $p.Close() }
