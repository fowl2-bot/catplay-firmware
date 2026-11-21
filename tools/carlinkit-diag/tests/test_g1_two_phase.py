"""Assert safety gating for one target-acknowledged volatile USB handoff."""
from pathlib import Path
import unittest
import tempfile
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]

class TwoPhaseUsbTest(unittest.TestCase):
    def test_target_go_protects_sole_udc(self):
        shell=(ROOT/'ondevice-g1-volatile-once.sh').read_text()
        start=shell.index(' start)')
        body=shell[start:]
        self.assertLess(body.index('ARMED > "$T/armed"'),body.index('GO_ACCEPTED'))
        self.assertLess(body.index('GO_ACCEPTED'),body.index('SUNXI_UNBOUND'))
        self.assertLess(body.index('WATCHDOG_ARMED'),body.index('SUNXI_UNBOUND'))
        self.assertIn('if [ "$go" -ne 1 ]; then log GO_NOT_RECEIVED; exit 69; fi',body)
        self.assertIn('while [ "$n" -lt 75 ]; do',body)
        self.assertIn('sleep 38',shell)
        self.assertIn('mem_snapshot BEFORE_G1_MKDIR',shell)
        self.assertIn('mem_snapshot AFTER_G1_MKDIR_FAILURE',shell)
        self.assertIn('/bin/dmesg -s 8192',shell)
        self.assertIn("/bin/grep -Ei '(page allocation failure|out of memory|kzalloc|kmalloc|configfs|gadget|slab)'",shell)
        self.assertIn('/usr/bin/tail -n 18',shell)
        self.assertIn('/bin/cat "$LOG"',shell)
        self.assertLess(shell.index('mem_snapshot AFTER_G1_MKDIR_FAILURE'),shell.index('/bin/cat "$LOG"'))
        self.assertIn('/proc/meminfo',shell)
        self.assertIn('/proc/buddyinfo',shell)
        self.assertLess(shell.index('mem_snapshot BEFORE_G1_MKDIR'),shell.index('log G1_MKDIR_FAILED'))
        self.assertNotIn('rm -rf',shell)

    def test_existing_android0_blocks_second_root_before_any_mutation(self):
        shell=(ROOT/'ondevice-g1-volatile-once.sh').read_text()
        preflight=shell.split('preflight() {',1)[1].split('\n}',1)[0]
        self.assertIn('[ ! -e /sys/class/android_usb/android0 ] && [ ! -L /sys/class/android_usb/android0 ] || return 27',preflight)
        self.assertIn('[ ! -e /sys/devices/virtual/android_usb/android0 ] || return 27',preflight)
        body=shell.split(' start)',1)[1]
        self.assertLess(body.index('preflight; code=$?'),body.index('mkdir "$T"'))
        self.assertLess(body.index('preflight; code=$?'),body.index('mkdir "$G"'))
        self.assertNotIn('rmdir /sys/class/android_usb',shell)

    def test_readonly_sunxi_inventory_exposes_config_function_links(self):
        shell=(ROOT/'ondevice-usb-readonly.sh').read_text()
        self.assertIn('configuration names and function link targets:',shell)
        self.assertIn('test -L "$link" || continue',shell)
        self.assertIn('readlink "$link"',shell)
        self.assertIn('unrecognised target',shell)
        self.assertNotIn('cat "$p/serialnumber"',shell)

    def test_windows_adb_drains_both_pipes_before_bounded_wait(self):
        ps=(ROOT/'windows-g1-volatile-once.ps1').read_text()
        body=ps.split('function RunAdb(',1)[1].split('\nfunction CaptureFailedStage(',1)[0]
        self.assertLess(body.index('StandardOutput.ReadToEndAsync()'),body.index('WaitForExit($timeoutMs)'))
        self.assertLess(body.index('StandardError.ReadToEndAsync()'),body.index('WaitForExit($timeoutMs)'))
        self.assertIn('$p.Kill($true)',body)
        self.assertIn('pipe-drain-timeout',body)
        self.assertNotIn('StandardOutput.ReadToEnd()',body)

    def test_native_adb_launch_drains_pipes_without_blocking_capture(self):
        ps=(ROOT/'windows-g1-volatile-once.ps1').read_text()
        launch=ps.split('function StartNativeTargetProcess {',1)[1].split('function CaptureNativeTargetProcessDiagnostic',1)[0]
        capture=ps.split('function CaptureNativeTargetProcessDiagnostic',1)[1].split('function WaitForTargetArmed',1)[0]
        self.assertIn('$script:nativeOutputTasks=@($proc.StandardOutput.ReadToEndAsync(),$proc.StandardError.ReadToEndAsync())',launch)
        self.assertIn('$script:nativeOutputTasks[0].Wait(750)',capture)
        self.assertIn('$script:nativeOutputTasks[1].Wait(750)',capture)
        self.assertNotIn('$proc.StandardOutput.ReadToEnd()',capture)
        self.assertNotIn('$proc.StandardError.ReadToEnd()',capture)

    def test_adb_push_eof_is_ambiguous_and_never_retried(self):
        ps=(ROOT/'windows-g1-volatile-once.ps1').read_text()
        self.assertIn("RAM_STAGING_AMBIGUOUS_EOF_ABORT_NO_RETRY",ps)
        self.assertIn("failed to read copy response: EOF",ps)
        block=ps.split('$push=RunAdb (',1)[1].split('$chk=RunAdb',1)[0]
        self.assertIn('if($push.code -ne 0)',block)
        self.assertIn('CaptureFailedStage $push',block)
        self.assertIn("throw 'Failed to stage RAM-only target script",block)
        self.assertEqual(block.count('push `"'),1)

    def test_windows_fails_closed_before_push_on_stock_android0(self):
        ps=(ROOT/'windows-g1-volatile-once.ps1').read_text()
        self.assertIn('STOCK_ANDROID0_PRESENT_G1_BLOCKED_BEFORE_PUSH',ps)
        self.assertIn('STOCK_ANDROID0_CHECK_INDETERMINATE_ADB_CODE=',ps)
        self.assertIn("@('/sys/class/android_usb/android0','/sys/devices/virtual/android_usb/android0')",ps)
        self.assertIn('shell /bin/ls -ld $androidPath',ps)
        self.assertLess(ps.index("foreach($androidPath in @('/sys/class/android_usb/android0'"),ps.index(' $push=RunAdb'))
        self.assertLess(ps.index('STOCK_ANDROID0_PRESENT_G1_BLOCKED_BEFORE_PUSH'),ps.index(' $push=RunAdb'))
        self.assertLess(ps.index('STOCK_ANDROID0_CHECK_INDETERMINATE_ADB_CODE='),ps.index(' $push=RunAdb'))
        self.assertIn('if($android0.code -ne 1 -or $android0.output -notmatch',ps)

    def test_wsl_port_dynamic_and_clones_fail_closed(self):
        ps=(ROOT/'windows-g1-volatile-once.ps1').read_text()
        fn=ps.split('function TestStockDescriptorBytesViaWsl {',1)[1].split('function VerifyUsbIpd {',1)[0]
        self.assertIn("root=pathlib.Path('/sys/bus/usb/devices')",fn)
        self.assertIn("if len(candidates) != 1:",fn)
        self.assertIn("print('AMBIGUOUS_OR_ABSENT')",fn)
        self.assertIn("(d/'idVendor')",fn)
        self.assertIn("(d/'idProduct')",fn)
        self.assertNotIn('devices/1-1/descriptors',fn)
        self.assertNotIn('devices/1-2/descriptors',fn)

    def test_wsl_descriptor_probe_drains_both_pipes_before_wait(self):
        ps=(ROOT/'windows-g1-volatile-once.ps1').read_text()
        fn=ps.split('function TestStockDescriptorBytesViaWsl {',1)[1].split('function VerifyUsbIpd {',1)[0]
        self.assertLess(fn.index('StandardOutput.ReadToEndAsync()'),fn.index('WaitForExit(12000)'))
        self.assertLess(fn.index('StandardError.ReadToEndAsync()'),fn.index('WaitForExit(12000)'))
        self.assertIn('Task]::WaitAll',fn)
        self.assertNotIn('StandardError.ReadToEnd()',fn)

    def test_wsl_descriptor_probe_fixture_exact_and_ambiguous(self):
        ps=(ROOT/'windows-g1-volatile-once.ps1').read_text()
        script=ps.split("$script=@'\n",1)[1].split("\n'@",1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            probe=script.replace("pathlib.Path('/sys/bus/usb/devices')",'pathlib.Path('+repr(str(root))+')')
            def run():
                return subprocess.run([sys.executable,'-c',probe],capture_output=True,text=True,check=True).stdout.strip()
            self.assertEqual(run(),'AMBIGUOUS_OR_ABSENT')
            a=root/'1-4';a.mkdir()
            (a/'idVendor').write_text('05ac\n')
            (a/'idProduct').write_text('12a8\n')
            (a/'descriptors').write_bytes(b'stock-fixture')
            import hashlib
            self.assertEqual(run(),'13 '+hashlib.sha256(b'stock-fixture').hexdigest())
            b=root/'1-1';b.mkdir()
            (b/'idVendor').write_text('05ac\n')
            (b/'idProduct').write_text('12a8\n')
            (b/'descriptors').write_bytes(b'stock-fixture')
            self.assertEqual(run(),'AMBIGUOUS_OR_ABSENT')

    def test_windows_waits_for_real_ack_and_verified_usb_before_go(self):
        ps=(ROOT/'windows-g1-volatile-once.ps1').read_text()
        self.assertIn('function StartNativeTargetProcess',ps)
        self.assertIn('function WaitForTargetArmed',ps)
        self.assertIn(' [switch]$InspectOnly,',ps)
        self.assertIn('READ_ONLY_TARGET_FORENSICS_COMPLETED_NO_GADGET_CHANGE',ps)
        self.assertIn('if($InspectOnly){',ps)
        self.assertIn('if(-not $Execute -and -not $InspectOnly)',ps)
        self.assertLess(ps.index('if($InspectOnly){'),ps.index('TARGET_NATIVE_PROCESS_SUBMITTED'))
        self.assertIn('function CaptureTargetMemorySnapshot',ps)
        for name in ('meminfo','buddyinfo','vmstat','zoneinfo','stock_udc','vm_min_free_kbytes','proc_mounts'):
            self.assertIn(f"name='{name}'",ps)
        self.assertIn('TARGET_MEMORY_{0}_KB=',ps)
        self.assertIn('CaptureTargetMemorySnapshot',ps)
        for name in ('kallsyms_gadgets_make','kallsyms_configfs_mkdir','slab_configfs','tracing_dir','tracing_gadgets_make','previous_ram_trial_dir','g1_root_state'):
            self.assertIn(f"name='{name}'",ps)
        self.assertIn("$request.ContainsKey('command')",ps)
        self.assertIn("TARGET_STATUS={3}",ps)
        self.assertIn("'TARGET_ERROR'",ps)
        self.assertIn("'OUTPUT_PRESENT'",ps)
        self.assertIn("No such file or directory",ps)
        self.assertIn('/bin/grep gadgets_make /proc/kallsyms',ps)
        self.assertIn('/bin/ls -ld /tmp/catplay-volatile-g1-once',ps)
        for name in ('android_class','android0_class','android0_devices','kernel_config_gz'):
            self.assertIn(f"name='{name}'",ps)
        self.assertNotIn('/bin/mkdir /sys/class/android_usb',ps)
        self.assertNotIn('shell /bin/cat /proc/kallsyms',ps)
        self.assertIn('g1-{0}-kernel-{1}.private.txt',ps)
        self.assertLess(ps.index('CaptureTargetMemorySnapshot\n  # Previous'), ps.index('TARGET_NATIVE_PROCESS_SUBMITTED'))
        self.assertIn('function CaptureFailedStage',ps)
        self.assertIn('g1-$RunId-adb-push-error.private.txt',ps)
        self.assertIn('RAM_STAGING_FAILED_ADB_CODE=',ps)
        self.assertIn('CaptureFailedStage $push',ps)
        self.assertLess(ps.index('CaptureFailedStage $push'),ps.index('TARGET_NATIVE_PROCESS_SUBMITTED'))
        self.assertIn('no gadget/UDC changes',ps)
        self.assertIn('function CaptureNativeTargetProcessDiagnostic',ps)
        self.assertIn('EXACT_STOCK_SETSID_PREFLIGHT_EXIT=',ps)
        self.assertIn('NATIVE_TARGET_PROCESS_EXIT=',ps)
        self.assertIn('AddSeconds(30)',ps)
        self.assertIn('while([DateTime]::UtcNow -lt $deadline)',ps)
        self.assertIn('V851SE_G1_START_PREFLIGHT_FAIL_', (ROOT/'ondevice-g1-volatile-once.sh').read_text())
        self.assertLess(ps.index('EXACT_STOCK_SETSID_PREFLIGHT_EXIT='),ps.index('TARGET_NATIVE_PROCESS_SUBMITTED'))
        self.assertIn('function CaptureTargetFailureTrace',ps)
        self.assertNotIn('if($proc.HasExited){return $false}',ps)
        self.assertIn('CaptureTargetFailureTrace',ps)
        self.assertLess(ps.index('if(-not $armed){'),ps.index("throw 'Target did not acknowledge armed state"))
        self.assertIn('function SendSingleGo',ps)
        self.assertIn("$check.output.Trim() -ceq 'ARMED'",ps)
        after=ps[ps.index("Log 'TARGET_NATIVE_PROCESS_SUBMITTED'"):]
        self.assertLess(after.index('WaitForTargetArmed'),after.index('VerifyUsbIpd'))
        self.assertLess(after.index('VerifyUsbIpd'),after.index('SendSingleGo'))
        self.assertLess(after.index('SendSingleGo'),after.index('OBSERVE+'))
        self.assertIn('GO`n',ps)
        self.assertNotIn('shell "/usr/bin/setsid /bin/sh {1} start',ps)

if __name__=='__main__':
    unittest.main()
