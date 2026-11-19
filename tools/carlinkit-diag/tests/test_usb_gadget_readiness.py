"""Offline-only coordinator risk posture and two-stage approval tests."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "usb_gadget_readiness.py"
spec = importlib.util.spec_from_file_location("usb_gadget_readiness", SOURCE)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


class ReadinessTests(unittest.TestCase):
    def complete_input(self):
        return {**{key: True for key, _ in checker.CHECKS},
                "udc_names": [checker.STOCK_UDC],
                "sunxi_bound_udc": checker.STOCK_UDC, "g1_bound_udc": ""}

    def test_default_blocks_all_and_does_not_access_device(self):
        result = checker.assess({})
        self.assertTrue(result["blocked"])
        self.assertEqual(result["effect"], "none")
        self.assertFalse(result["device_commands"])
        self.assertGreaterEqual(len(result["blockers"]), 14)

    def test_readonly_phase_does_not_require_switch_approval_or_gadget(self):
        observations = {k: True for k, _ in checker.READ_ONLY_CHECKS}
        self.assertFalse(checker.assess(observations, "read-only")["blocked"])
        self.assertTrue(checker.assess(observations, "usb-switch")["blocked"])

    def test_manual_power_cycle_replaces_watchdog_precondition(self):
        obs = self.complete_input()
        self.assertNotIn("watchdog_rollback_tested", obs)
        self.assertNotIn("recovery_without_reboot", obs)
        self.assertFalse(checker.assess(obs)["blocked"])
        obs["power_cycle_available"] = False
        self.assertTrue(checker.assess(obs)["blocked"])

    def test_two_distinct_user_approvals(self):
        obs = self.complete_input()
        obs["live_readonly_approval"] = False
        self.assertTrue(checker.assess(obs, "read-only")["blocked"])
        obs["live_readonly_approval"] = True
        obs["separate_device_change_approval"] = False
        self.assertFalse(checker.assess(obs, "read-only")["blocked"])
        self.assertTrue(checker.assess(obs, "usb-switch")["blocked"])

    def test_same_daemon_ffs_must_be_proven(self):
        obs = self.complete_input()
        obs["ffs_adb_initialized_by_existing_adbd"] = False
        self.assertTrue(checker.assess(obs)["blocked"])
        obs["ffs_adb_initialized_by_existing_adbd"] = True
        self.assertFalse(checker.assess(obs)["blocked"])

    def test_wrong_udc_and_competing_gadget_blocks(self):
        obs = self.complete_input()
        obs["udc_names"] = [checker.STOCK_UDC, "unverified-second-udc"]
        obs["g1_bound_udc"] = checker.STOCK_UDC
        result = checker.assess(obs)
        self.assertTrue(result["blocked"])
        self.assertEqual(len(result["blockers"]), 2)

    def test_wrong_type_unknown_phase_and_truthy_string_block(self):
        for data in (None, [], "usb", 45):
            with self.assertRaises(ValueError):
                checker.assess(data)
        with self.assertRaises(ValueError):
            checker.assess({}, "execute")
        obs = self.complete_input()
        obs["separate_device_change_approval"] = "true"
        self.assertTrue(checker.assess(obs)["blocked"])

    def test_cli_redacts_private_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            private = Path(tmp) / "private-snapshot.json"
            private.write_text('{"unique_serial":"DO_NOT_PRINT", "wifi_adb_connected":false}')
            run = subprocess.run([sys.executable, str(SOURCE), "--snapshot", str(private)],
                                 text=True, capture_output=True, check=True)
            self.assertNotIn("DO_NOT_PRINT", run.stdout)
            self.assertNotIn(str(private), run.stdout)
            self.assertIn('"blocked": true', run.stdout)


if __name__ == "__main__":
    unittest.main()
