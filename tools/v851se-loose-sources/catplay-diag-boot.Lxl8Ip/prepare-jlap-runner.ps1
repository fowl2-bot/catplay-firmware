$ErrorActionPreference = 'Stop'
$original = 'C:\ProgramData\CatPlay\bringup-l3b'
$dest = 'C:\ProgramData\CatPlay\diag-clean-6614860e'
$fitHash = '6614860e14b128549ff48c23cf5212370b4d9819ea1ac8b32c59280563dd22d9'
$wifiHash = 'e96edef06765d5e966b8250b8f050f44892f1713cb076c0cb59528d23cda6578'
$fitFile = 'catplay-diag-l3b-6614860e.fit'
$wifiFile = 'catplay-diag-wifi-e96edef0.tar.gz'
foreach ($pair in @(@($fitFile,$fitHash),@($wifiFile,$wifiHash))) {
    if ((Get-FileHash (Join-Path $dest $pair[0])).Hash -ne $pair[1]) { throw "Artifact hash mismatch: $($pair[0])" }
}
foreach ($file in @('sunxi-spl.bin','u-boot.bin')) {
    $source = Join-Path $original $file
    $target = Join-Path $dest $file
    Copy-Item -LiteralPath $source -Destination $target
    if ((Get-FileHash $source).Hash -ne (Get-FileHash $target).Hash) { throw "Boot helper copy mismatch: $file" }
}
$oldScript = Get-Content -LiteralPath (Join-Path $original 'l3b-boot.sh') -Raw
$bootScript = $oldScript.Replace('bringup-l3b','diag-clean-6614860e').Replace('l3b-stage1.fit',$fitFile).Replace('faee86090ac373ab6d99a84992800327d5ac7ba922de8c1107d68cae9373a551',$fitHash)
if (-not $bootScript.Contains($fitHash) -or -not $bootScript.Contains($fitFile) -or -not $bootScript.Contains("NO_1F3A_EFE8_IN_WSL")) { throw 'Unexpected source runner' }
Set-Content -LiteralPath (Join-Path $dest 'l3b-boot.sh') -Value ($bootScript.Replace("`r`n","`n")) -Encoding ascii -NoNewline
$wrapper = Get-Content -LiteralPath (Join-Path $original 'run-l3b-wsl.ps1') -Raw
$wrapper = $wrapper.Replace('bringup-l3b','diag-clean-6614860e')
$anchor = '  if ($usbList -notmatch "2-4\s+1f3a:efe8.*Attached") {'
if (-not $wrapper.Contains($anchor)) { throw 'Unexpected Windows wrapper' }
$wrapper = $wrapper.Replace($anchor, '  if ($usbList -notmatch "(?m)^\s*2-4\s+1f3a:efe8\b") { WLog "EXPECTED_FEL_ABSENT"; exit 3 }' + "`r`n" + $anchor)
$tokens = $null
$errors = $null
[void][System.Management.Automation.Language.Parser]::ParseInput($wrapper,[ref]$tokens,[ref]$errors)
if ($errors.Count -gt 0) { throw "PowerShell parse check failed: $errors" }
Set-Content -LiteralPath (Join-Path $dest 'run-l3b-wsl.ps1') -Value $wrapper -Encoding ascii
Write-Output 'ARTIFACTS_AND_RUNNER_READY'
$usb = (& 'C:\Program Files\usbipd-win\usbipd.exe' list) -join "`n"
$usb -split "`n" | Where-Object { $_ -match '2-4\s+(05ac:12a8|1f3a:efe8)' }
