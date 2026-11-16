# Non-invasive local Wi-Fi inventory for user's Carlinkit dongle. No admin needed.
# Runs while laptop is temporarily off the internet. No state changes on the dongle.
param(
    [string]$OutputDir = $env:TEMP
)
$ErrorActionPreference = 'Stop'
$stamp = [datetime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
$path = Join-Path $OutputDir "carlinkit-wifi-readonly-$stamp.json"

function Test-TcpPort([string]$HostName, [int]$Port, [int]$TimeoutMs = 650) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $async = $client.BeginConnect($HostName, $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne($TimeoutMs)) { return 'timeout' }
        try { $client.EndConnect($async); return 'open' }
        catch [System.Net.Sockets.SocketException] {
            if ($_.Exception.SocketErrorCode -eq [System.Net.Sockets.SocketError]::ConnectionRefused) { return 'closed' }
            return "error: $($_.Exception.SocketErrorCode)"
        }
    } catch { return "error: $($_.Exception.Message)" }
    finally { $client.Close() }
}

function Get-Version([string]$HostName) {
    $url = "http://$HostName/cgi-bin/getversion.cgi"
    $request = [System.Net.HttpWebRequest][System.Net.WebRequest]::Create($url)
    $request.Method = 'GET'
    $request.Proxy = $null
    $request.Timeout = 2500
    $request.ReadWriteTimeout = 2500
    $request.AllowAutoRedirect = $false
    $request.UserAgent = 'Carlinkit-ReadOnly-Inventory/1.0'
    $response = $null
    try {
        $response = [System.Net.HttpWebResponse]$request.GetResponse()
        $stream = $response.GetResponseStream()
        $reader = [System.IO.StreamReader]::new($stream)
        try { $body = $reader.ReadToEnd() }
        finally { $reader.Dispose() }
        return [ordered]@{ url = $url; status = [int]$response.StatusCode; text = $body.Substring(0,[Math]::Min($body.Length,12000)) }
    } catch {
        return [ordered]@{ url = $url; error = $_.Exception.Message }
    } finally { if ($response) { $response.Dispose() } }
}

Write-Host 'Connect your Windows laptop to the dongle Wi-Fi, then press Enter here.'
Write-Host 'No internet connection is needed during the capture.'
$null = Read-Host 'Press Enter when connected'
$interfaces = @(Get-NetIPConfiguration | ForEach-Object {
    [ordered]@{
        interface = $_.InterfaceAlias
        ipv4 = @($_.IPv4Address | ForEach-Object { $_.IPAddress })
        gateway = @($_.IPv4DefaultGateway | ForEach-Object { $_.NextHop })
    }
})
$hosts = @('192.168.50.100', '192.168.1.101')
$entries = @()
foreach ($h in $hosts) {
    Write-Host "Probing $h (read-only)..."
    $ports = [ordered]@{}
    foreach ($p in @(80, 22, 23, 5555)) { $ports["$p"] = Test-TcpPort $h $p }
    $version = if ($ports['80'] -eq 'open') { Get-Version $h } else { [ordered]@{ skipped = 'No open port 80' } }
    $entries += [ordered]@{ host = $h; ports = $ports; version = $version }
}
$report = [ordered]@{
    tool = 'carlinkit-wifi-readonly-v1'
    captured_utc = [datetime]::UtcNow.ToString('o')
    note = 'No CGI submission, no config changes, no authentication attempts, no root shell, no firmware writes.'
    interfaces = $interfaces
    hosts = $entries
}
$report | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $path -Encoding UTF8
Write-Host "Saved: $path"
Write-Host 'Reconnect to your normal Wi-Fi. The saved JSON can then be inspected remotely.'
