$ErrorActionPreference = 'Stop'
Import-Module 'C:\ProgramData\CatPlay\WiFiCoord\code\WindowsWifi.Native.psm1' -Force -DisableNameChecking
$original = Get-WindowsWifiProfile -Interface WiFi
if ($original -ne 'Kronos') { throw "Unexpected starting Wi-Fi profile: $original" }
$wired = Get-NetIPConfiguration -InterfaceAlias Ethernet
if ($wired.NetAdapter.Status -ne 'Up' -or -not $wired.IPv4DefaultGateway) { throw 'Independent wired default route unavailable' }
$name = 'CatPlay-RAM-ISSUE284'
$task = 'CatPlay-284-WiFiRestore'
if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { throw 'Recovery task already exists' }
$xml = Join-Path $env:TEMP ("catplay-284-" + [Guid]::NewGuid() + ".xml")
$profile = @'
<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
<name>CatPlay-RAM-ISSUE284</name><SSIDConfig><SSID><name>CatPlay-RAM</name></SSID></SSIDConfig>
<connectionType>ESS</connectionType><connectionMode>manual</connectionMode>
<MSM><security><authEncryption><authentication>WPA2PSK</authentication><encryption>AES</encryption><useOneX>false</useOneX></authEncryption>
<sharedKey><keyType>passPhrase</keyType><protected>false</protected><keyMaterial>12345678</keyMaterial></sharedKey>
</security></MSM></WLANProfile>
'@
$recovery = New-ScheduledTaskAction -Execute 'netsh.exe' -Argument 'wlan connect name=Kronos interface=WiFi'
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2)
Register-ScheduledTask -TaskName $task -Action $recovery -Trigger $trigger -User SYSTEM -RunLevel Highest | Out-Null
$started = Get-Date
try {
    Set-Content -LiteralPath $xml -Value $profile -Encoding utf8
    netsh wlan add profile "filename=$xml" interface=WiFi user=all
    if ($LASTEXITCODE -ne 0) { throw 'Temporary profile creation failed' }
    Remove-Item -LiteralPath $xml
    netsh wlan connect "name=$name" interface=WiFi
    if ($LASTEXITCODE -ne 0) { throw 'Connect request failed' }
    for ($i=0; $i -lt 12; $i++) {
        Start-Sleep -Seconds 1
        $wifi = Get-WindowsWifiProfile -Interface WiFi
        $address = Get-NetIPAddress -InterfaceAlias WiFi -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object IPAddress -Like '192.168.50.*' | Select-Object -First 1 -ExpandProperty IPAddress
        if ($wifi -eq $name -and $address) { break }
    }
    Write-Output "PROFILE=$wifi ADDRESS=$address"
    netsh wlan show interfaces | Select-String 'State|SSID|BSSID|Channel'
    if ($wifi -eq $name -and $address) {
        ping.exe -n 2 -w 1000 -S $address 192.168.50.1
    }
    Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-WLAN-AutoConfig/Operational';StartTime=$started;Id=8000,8001,8002,11000,11001,11002,11004,11005,11006} -ErrorAction SilentlyContinue | Select-Object -First 10 Id,Message | Format-List
}
finally {
    netsh wlan connect 'name=Kronos' interface=WiFi
    for ($i=0; $i -lt 10; $i++) {
        Start-Sleep -Seconds 1
        if ((Get-WindowsWifiProfile -Interface WiFi) -eq 'Kronos') { break }
    }
    $restored = Get-WindowsWifiProfile -Interface WiFi
    Write-Output "RESTORED=$restored"
    netsh wlan delete profile "name=$name" interface=WiFi
    if (Test-Path -LiteralPath $xml) { Remove-Item -LiteralPath $xml }
    if ($restored -eq 'Kronos') { Unregister-ScheduledTask -TaskName $task -Confirm:$false }
}
