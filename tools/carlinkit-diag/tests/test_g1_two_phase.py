"""Assert safety gating for one target-acknowledged volatile USB handoff."""
from pathlib import Path
import unittest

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
        self.assertIn('while [ "$n" -lt 35 ]; do',body)
        self.assertIn('sleep 38',shell)
        self.assertNotIn('rm -rf',shell)

    def test_windows_waits_for_real_ack_and_verified_usb_before_go(self):
        ps=(ROOT/'windows-g1-volatile-once.ps1').read_text()
        self.assertIn('function StartNativeTargetProcess',ps)
        self.assertIn('function WaitForTargetArmed',ps)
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
