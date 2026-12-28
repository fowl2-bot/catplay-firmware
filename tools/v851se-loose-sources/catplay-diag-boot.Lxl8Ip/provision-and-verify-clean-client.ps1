$ErrorActionPreference = 'Stop'
$key = [Guid]::NewGuid().ToString('N').Substring(0,24)
$p = [System.IO.Ports.SerialPort]::new('COM4',115200)
$p.DtrEnable = $true
$p.ReadTimeout = 450
$p.WriteTimeout = 2000
function Invoke-Diag($command, $seconds) {
    if ($command.Length -gt 950) { throw "Diagnostic command too long: $($command.Length)" }
    $p.DiscardInBuffer()
    $p.Write($command + "`n")
    $deadline = [DateTime]::UtcNow.AddSeconds($seconds)
    do {
        try { $line = $p.ReadLine() }
        catch [TimeoutException] { continue }
        if ($line -notmatch '^[0-9a-f]{24}$') { Write-Output $line }
        if ($line -match '^SH_END rc=0$') { return }
        if ($line -match '^SH_END rc=') { throw "Target command failed: $line" }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Timed out waiting for AP provisioning'
}
$command = 'set -e; ps | grep -E "^ *[0-9]+ root .* /usr/bin/hostapd -t /run/catplay-wifi/hostapd.conf$" | while read pid rest; do kill "$pid"; done; sleep 1; sed -i "s/^wpa_passphrase=.*/wpa_passphrase=' + $key + '/" /run/catplay-wifi/hostapd.conf; printf "%s\n" ' + $key + ' > /run/catplay-wifi-key; export LD_LIBRARY_PATH=/usr/lib; /usr/bin/hostapd -t /run/catplay-wifi/hostapd.conf </dev/null >/var/log/hostapd-provisioned.log 2>&1 & echo $! > /run/catplay-wifi/hostapd-provisioned.pid; sleep 7; grep AP-ENABLED /var/log/hostapd-provisioned.log'
$p.Open()
try { Invoke-Diag ("SH " + $command) 12 } finally { $p.Close() }

Import-Module 'C:\ProgramData\CatPlay\WiFiCoord\code\WindowsWifi.Native.psm1' -Force -DisableNameChecking
$original = Get-WindowsWifiProfile -Interface WiFi
if ($original -ne 'Kronos') { throw "Unexpected starting Wi-Fi profile: $original" }
$wired = Get-NetIPConfiguration -InterfaceAlias Ethernet
if ($wired.NetAdapter.Status -ne 'Up' -or -not $wired.IPv4DefaultGateway) { throw 'Independent wired default route unavailable' }
$name = 'CatPlay-RAM-Provisioned284'
$task = 'CatPlay-284-ProvisionedWiFiRestore'
if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { throw 'Recovery task already exists' }
$xml = Join-Path $env:TEMP ("catplay-provisioned-284-" + [Guid]::NewGuid() + '.xml')
$profile = @"
<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
<name>$name</name><SSIDConfig><SSID><name>CatPlay-RAM</name></SSID></SSIDConfig>
<connectionType>ESS</connectionType><connectionMode>manual</connectionMode>
<MSM><security><authEncryption><authentication>WPA2PSK</authentication><encryption>AES</encryption><useOneX>false</useOneX></authEncryption>
<sharedKey><keyType>passPhrase</keyType><protected>false</protected><keyMaterial>$key</keyMaterial></sharedKey>
</security></MSM></WLANProfile>
"@
$recovery = New-ScheduledTaskAction -Execute 'netsh.exe' -Argument 'wlan connect name=Kronos interface=WiFi'
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2)
Register-ScheduledTask -TaskName $task -Action $recovery -Trigger $trigger -User SYSTEM -RunLevel Highest | Out-Null
try {
    Set-Content -LiteralPath $xml -Value $profile -Encoding utf8
    netsh wlan add profile "filename=$xml" interface=WiFi user=all | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Temporary profile creation failed' }
    Remove-Item -LiteralPath $xml
    for ($i=0; $i -lt 12; $i++) {
        $scan = (netsh wlan show networks mode=bssid interface=WiFi) -join "`n"
        if ($scan.Contains('CatPlay-RAM') -and $scan.Contains('<REDACTED-WLAN-MAC>')) { break }
        Start-Sleep -Seconds 1
    }
    if (-not $scan.Contains('CatPlay-RAM')) { throw 'Provisioned RAM AP not visible' }
    netsh wlan connect "name=$name" interface=WiFi | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Connect request failed' }
    $wifi = $null
    $address = $null
    for ($i=0; $i -lt 20; $i++) {
        Start-Sleep -Seconds 1
        $wifi = Get-WindowsWifiProfile -Interface WiFi
        $address = Get-NetIPAddress -InterfaceAlias WiFi -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object IPAddress -Like '192.168.50.*' | Select-Object -First 1 -ExpandProperty IPAddress
        if ($wifi -eq $name -and $address) { break }
    }
    Write-Output "PROFILE=$wifi ADDRESS=$address"
    netsh wlan show interfaces | Select-String 'State|SSID|BSSID|Channel'
    if ($wifi -ne $name -or -not $address) { throw 'Independent client did not associate and receive DHCP' }
    ping.exe -n 2 -w 1000 -S $address 192.168.50.1
    if ($LASTEXITCODE -ne 0) { throw 'Diagnostic gateway ping failed' }
} finally {
    netsh wlan connect 'name=Kronos' interface=WiFi | Out-Null
    for ($i=0; $i -lt 12; $i++) {
        Start-Sleep -Seconds 1
        if ((Get-WindowsWifiProfile -Interface WiFi) -eq 'Kronos') { break }
    }
    $restored = Get-WindowsWifiProfile -Interface WiFi
    Write-Output "RESTORED=$restored"
    netsh wlan delete profile "name=$name" interface=WiFi | Out-Null
    if (Test-Path -LiteralPath $xml) { Remove-Item -LiteralPath $xml }
    if ($restored -eq 'Kronos') { Unregister-ScheduledTask -TaskName $task -Confirm:$false }
}
