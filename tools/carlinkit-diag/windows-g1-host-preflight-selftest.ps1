# Read-only native Windows verification of a proposed V851SE host USB gate.
# Uses the real runner's function bodies; NEVER uses its -Execute entry point.
param([string]$Runner)
$ErrorActionPreference='Stop'
if(-not (Test-Path -LiteralPath $Runner)){throw 'Source Windows runner is missing'}
$t=$null;$e=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$t,[ref]$e)
if(@($e).Count -ne 0){throw 'Runner PowerShell syntax invalid'}
foreach($name in @('TestUsbIpdTargetLine','TestStockDescriptorBytesViaWsl','VerifyUsbIpd')){
 $fs=@($ast.FindAll({param($node)
   $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name
 },$true))
 if($fs.Count -ne 1){throw 'Host gate missing/ambiguous required function'}
 . ([ScriptBlock]::Create($fs[0].Extent.Text))
}
$attached='1-2    05ac:12a8    Apple Mobile Device USB Composite Device    Attached'
$shared='1-2    05ac:12a8    Apple Mobile Device USB Composite Device    Shared (forced)'
$wrongbus='1-7    05ac:12a8    Apple Mobile Device USB Composite Device    Attached'
$badstate='1-2    05ac:12a8    Apple Mobile Device USB Composite Device    Not shared'
if(-not (TestUsbIpdTargetLine ($attached+"`r`n"))){throw 'Native CRLF Attached baseline rejected'}
if(-not (TestUsbIpdTargetLine ($shared+"`r`n"))){throw 'Native CRLF Shared baseline rejected'}
if(-not (TestUsbIpdTargetLine $attached)){throw 'Attached baseline rejected'}
if(-not (TestUsbIpdTargetLine $shared)){throw 'Shared forced baseline rejected'}
if(TestUsbIpdTargetLine $wrongbus){throw 'Wrong physical bus accepted'}
if(TestUsbIpdTargetLine $badstate){throw 'Unrecognised host state accepted'}
if(TestUsbIpdTargetLine ($attached+"`n"+$shared)){throw 'Duplicate target accepted'}
$raw=(usbipd.exe list | Out-String)
if($LASTEXITCODE -ne 0 -or -not (TestUsbIpdTargetLine $raw)){
 throw 'Actual physical BUSID/VID/PID unexpected'
}
if(-not (TestStockDescriptorBytesViaWsl)){
 throw 'Actual WSL raw 385-byte USB descriptor SHA mismatch/unavailable'
}
VerifyUsbIpd
Write-Output 'NATIVE_WINDOWS_HOST_USB_SELFTEST_PASS'
Write-Output 'USBIPD_LABEL_ACCEPTANCE_ATTACHED_AND_SHARED_FORCED_VERIFIED'
Write-Output 'PnP_HEALTHY_AND_WSL_RAW_385_DESCRIPTOR_SHA_VERIFIED'
