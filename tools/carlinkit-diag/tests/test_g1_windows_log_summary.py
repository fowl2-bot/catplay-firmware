import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

R=Path(__file__).resolve().parents[1]
p=R/'g1_windows_log_summary.py'
spec=importlib.util.spec_from_file_location('g1_windows_log_summary',p)
mod=importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class OfflineWindowsLogSummaryTests(unittest.TestCase):
    def test_new_windows_usbipd_identity_marker_is_supported(self):
        d=mod.summarise('Validated home profile, dongle profile, target script and exact physical USB 1-2 identity/raw descriptors.\n')
        self.assertEqual(d['classification'],'host_runner_entered_target_stage_unknown')
        self.assertTrue(d['events']['host_validation_verified_descriptors'])
        self.assertFalse(d['verified_usb_adb_success'])

    def test_observed_preflight_fail_does_not_become_usb_trial(self):
        s=('Validated home profile, dongle profile, target script and physical USB 1-2 attachment.\n'
           'Target preflight refused: V851SE_G1_PREFLIGHT_FAIL_11\n'
           'Aborted before USB trial: temporary TCP adbd stop request=http-response\n'
           'FINISHED launch_attempt=False target_preflight=False home_wifi_restored=True host_guard=True\n'
           'Main process restored Wi-Fi')
        d=mod.summarise(s)
        self.assertEqual(d['classification'],'target_preflight_abort_observed')
        self.assertEqual(d['preflight_abort_code'],'11')
        self.assertFalse(d['verified_usb_adb_success'])
        self.assertFalse(d['verified_stock_descriptor_restoration'])
        self.assertTrue(d['events']['home_wifi_restored_by_guard'])

    def test_host_usbipd_change_after_preflight_is_a_no_launch_abort(self):
        s=('Validated home profile, dongle profile, target script and physical USB 1-2 attachment.\n'
           'Dongle Wi-Fi associated\nTCP ADB device ready\n'
           'Target preflight PASS: stock kernel, sole owner, tmpfs, single daemon and tools\n'
           'EXPERIMENT_STOP: Exact physical USBIPD baseline missing: 1-2 05ac:12a8 Attached\n'
           'FINISHED launch_attempt=False target_preflight=True home_wifi_restored=True host_guard=True\n'
           'Main process restored Wi-Fi\n')
        d=mod.summarise(s)
        self.assertEqual(d['classification'],'host_usbipd_gate_abort_after_target_preflight')
        self.assertTrue(d['events']['target_preflight_pass'])
        self.assertFalse(d['events']['target_launch_attempt'])
        self.assertFalse(d['verified_usb_adb_success'])
        self.assertFalse(d['verified_stock_descriptor_restoration'])

    def test_target_launch_is_not_proof_of_usb_success_or_restoration(self):
        d=mod.summarise('Target preflight PASS:\nSingle target volatile trial launch attempted,\n'
                        'End-of-trial stock USBIPD identity=True\n')
        self.assertEqual(d['classification'],'target_launch_attempt_reported_execution_unverified')
        self.assertFalse(d['verified_usb_adb_success'])
        self.assertFalse(d['verified_stock_descriptor_restoration'])

    def test_missing_log_is_unknown_not_failure(self):
        d=mod.summarise('')
        self.assertEqual(d['classification'],'no_recognised_run_events')
        self.assertEqual(d['target_running_state'],'unknown_without_fresh_read_only_device_observation')

    def test_inconsistent_source_fails_to_manual_review(self):
        d=mod.summarise('Target preflight PASS: V851SE_G1_PREFLIGHT_FAIL_14')
        self.assertEqual(d['classification'],'inconsistent_log_requires_manual_review')

    def test_private_literals_never_reprinted(self):
        with tempfile.TemporaryDirectory() as tmp:
            private=Path(tmp)/'SECRET_DEVICE_SERIAL.txt'
            private.write_text('device-key=SECRET123\nTarget preflight refused: V851SE_G1_PREFLIGHT_FAIL_12')
            r=subprocess.run([sys.executable,str(p),str(private)],capture_output=True,text=True)
            self.assertEqual(r.returncode,0)
            self.assertNotIn('SECRET',r.stdout)
            self.assertNotIn('SECRET',r.stderr)
            self.assertEqual(json.loads(r.stdout)['preflight_abort_code'],'12')

    def test_missing_private_file_does_not_disclose_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            private=Path(tmp)/'SECRET_DEVICE_SERIAL.txt'
            r=subprocess.run([sys.executable,str(p),str(private)],capture_output=True,text=True)
            self.assertEqual(r.returncode,2)
            self.assertNotIn('SECRET',r.stderr)

    def test_exact_version_gate_before_adbd_cgi(self):
        s=(R/'windows-g1-volatile-once.ps1').read_text()
        self.assertIn('function VerifyExactStockIdentity',s)
        self.assertIn('function TestExactStockVersionText([string]$body)',s)
        self.assertIn('TestExactStockVersionText $body',s)
        for expected in ('202507291728CA','v851se-yunlian-cp',"custom='yunlian'"):
            self.assertIn(expected,s)
        self.assertNotIn('ConvertFrom-Json -ErrorAction Stop',s)
        self.assertIn('Wrong identity key count',s)
        self.assertLess(s.index('if(-not (VerifyExactStockIdentity))'),s.index("$server=RunAdb 'start-server'"))
        self.assertLess(s.index('if(-not (VerifyExactStockIdentity))'),s.index('if(-not (Port 5555))'))


if __name__=='__main__':
    unittest.main()
