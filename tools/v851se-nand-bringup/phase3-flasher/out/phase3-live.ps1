
param([ValidateSet('read','send','status')][string]$Action, [string]$Command, [string]$File)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
function Open-DiagPort {
    # serial_helper-compatible line exchange on the diagnostic CDC-ACM port.
    param([string]$PortName = 'COM4', [int]$ReadTimeoutMs = 1500)
    $p = [System.IO.Ports.SerialPort]::new($PortName, 115200, [System.IO.Ports.Parity]::None, 8, [System.IO.Ports.StopBits]::One)
    $p.ReadTimeout = $ReadTimeoutMs
    $p.NewLine = "`n"
    $p.DtrEnable = $true
    $p.RtsEnable = $true
    $p.Open()
    return $p
}

function Invoke-DiagCommand {
    # Send one line command and read until the reply prefix, skipping the
    # async HEARTBEAT / CATPLAY_L3B_DIAG chatter lines.
    param($Port, [string]$Command, [string]$ReplyPrefix, [int]$TimeoutSec = 12)
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSec)
    $lines = New-Object System.Collections.Generic.List[string]
    $Port.WriteLine($Command)
    while ([DateTime]::UtcNow -lt $deadline) {
        $line = $null
        try { $line = $Port.ReadLine() } catch { }
        if ($null -eq $line) { continue }
        if ($line.StartsWith('HEARTBEAT ') -or $line.StartsWith('CATPLAY_L3B_DIAG ')) { continue }
        $lines.Add($line.TrimEnd("`r"))
        if ($line.StartsWith($ReplyPrefix)) {
            return @{ ok = $true; reply = $line; lines = $lines }
        }
    }
    return @{ ok = $false; reply = $null; lines = $lines }
}

function Invoke-DiagSh {
    # Read an SH reply: skip async chatter, collect SH_BEGIN .. SH_END rc=.
    param($Port, [string]$Command, [int]$TimeoutSec = 45)
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSec)
    $lines = New-Object System.Collections.Generic.List[string]
    $body = New-Object System.Collections.Generic.List[string]
    $inBody = $false
    $Port.WriteLine($Command)
    while ([DateTime]::UtcNow -lt $deadline) {
        $line = $null
        try { $line = $Port.ReadLine() } catch { }
        if ($null -eq $line) { continue }
        if ($line.StartsWith('HEARTBEAT ') -or $line.StartsWith('CATPLAY_L3B_DIAG ')) { continue }
        $lines.Add($line.TrimEnd("`r"))
        if (-not $inBody) {
            if ($line.StartsWith('SH_BEGIN')) { $inBody = $true }
        } else {
            if ($line.StartsWith('SH_END rc=')) {
                $rc = -1
                if ($line -match '^SH_END rc=(\d+)') { $rc = [int]$Matches[1] }
                return @{ ok = $true; rc = $rc; body = $body; lines = $lines }
            }
            $body.Add($line)
        }
    }
    return @{ ok = $false; rc = -1; body = $body; lines = $lines }
}


$port = Open-DiagPort
try {
    if ($Action -eq 'status') {
        $res = Invoke-DiagCommand -Port $port -Command $Command -ReplyPrefix ($Command + ' ')
        if (-not $res.ok) { throw 'COM4 status timeout' }
        Write-Output $res.reply
    } elseif ($Action -eq 'read') {
        $res = Invoke-DiagSh -Port $port -Command ('SH ' + $Command) -TimeoutSec 35
        $res.body | Write-Output
        if (-not $res.ok -or $res.rc -ne 0) { throw ('COM4 shell rc=' + $res.rc) }
    } else {
        $base='C:\ProgramData\CatPlay\phase2-ro'
        if ($File -notmatch '^[a-z0-9][a-z0-9._-]+$') { throw 'Invalid file name' }
        $path=Join-Path $base $File
        $sha=(Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
        $blocks=[int][math]::Ceiling((Get-Item -LiteralPath $path).Length / 512.0)
        $load='SH (umask 077; ulimit -f {0}; exec timeout 60 nc -l -s 10.42.0.2 -p 9002) > /tmp/{1}.incoming 2>/tmp/phase3-recv.err < /dev/null &'
        $res=Invoke-DiagSh -Port $port -Command ($load -f $blocks,$File)
        if (-not $res.ok -or $res.rc -ne 0) { throw 'Could not start RAM receiver' }
        $client=[Net.Sockets.TcpClient]::new([Net.IPEndPoint]::new([Net.IPAddress]::Parse('10.42.0.1'),0))
        try {
            $connect=$client.ConnectAsync('10.42.0.2',9002)
            if (-not $connect.Wait(5000)) { throw 'RAM receiver did not answer' }
            $null = $connect.GetAwaiter().GetResult()
            $client.SendTimeout=15000
            $stream=$client.GetStream()
            $src=[IO.File]::OpenRead($path)
            try { $src.CopyTo($stream) } finally { $src.Dispose() }
            $client.Client.Shutdown([Net.Sockets.SocketShutdown]::Send)
        } finally { $client.Dispose() }
        $check='SH set -- $(sha256sum /tmp/{1}.incoming); test "$1" = {0} && mv /tmp/{1}.incoming /tmp/{1}'
        for ($i=0; $i -lt 8; $i++) {
            $res=Invoke-DiagSh -Port $port -Command ($check -f $sha,$File)
            if ($res.ok -and $res.rc -eq 0) { Write-Output "$File $sha OK"; break }
            if ($i -eq 7) { throw 'RAM transfer failed SHA-256 check' }
            Start-Sleep -Milliseconds 200
        }
    }
} finally { $port.Dispose() }
