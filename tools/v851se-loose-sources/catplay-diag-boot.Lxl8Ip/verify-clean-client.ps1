$ErrorActionPreference = 'Stop'
$p = [System.IO.Ports.SerialPort]::new('COM4', 115200)
$p.DtrEnable = $true
$p.ReadTimeout = 450
$p.WriteTimeout = 2000
$p.Open()
try {
    $p.DiscardInBuffer()
    $p.Write("SH cat /run/catplay-wifi-key`n")
    $key = $null
    $deadline = [DateTime]::UtcNow.AddSeconds(6)
    do {
        try { $line = $p.ReadLine().Trim() }
        catch [TimeoutException] { continue }
        if ($line -match '^[0-9a-f]{24}$') { $key = $line }
        if ($line -match '^SH_END rc=0$') { break }
        if ($line -match '^SH_END rc=') { throw "Could not read RAM AP key: $line" }
    } while ([DateTime]::UtcNow -lt $deadline)
} finally { $p.Close() }
if ($key -notmatch '^[0-9a-f]{24}$') { throw 'RAM AP key unavailable' }

Import-Module 'C:\ProgramData\CatPlay\WiFiCoord\code\WindowsWifi.Native.psm1' -Force -DisableNameChecking
$original = Get-WindowsWifiProfile -Interface WiFi
if ($original -ne 'Kronos') { throw "Unexpected starting Wi-Fi profile: $original" }
$wired = Get-NetIPConfiguration -InterfaceAlias Ethernet
if ($wired.NetAdapter.Status -ne 'Up' -or -not $wired.IPv4DefaultGateway) { throw 'Independent wired default route unavailable' }
$name = 'CatPlay-RAM-Clean284'
$task = 'CatPlay-284-CleanWiFiRestore'
if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { throw 'Recovery task already exists' }
$xml = Join-Path $env:TEMP ("catplay-clean-284-" + [Guid]::NewGuid() + '.xml')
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
$started = Get-Date
try {
    Set-Content -LiteralPath $xml -Value $profile -Encoding utf8
    netsh wlan add profile "filename=$xml" interface=WiFi user=all | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Temporary profile creation failed' }
    Remove-Item -LiteralPath $xml
    netsh wlan connect "name=$name" interface=WiFi | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Connect request failed' }
    $wifi = $null
    $address = $null
    for ($i=0; $i -lt 15; $i++) {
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
