"""Pure host simulation: no dongle, TCP, USB, or system changes."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / "usb_gadget_readiness.py"
spec = importlib.util.spec_from_file_location("usb_gadget_readiness", SRC)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


class ReadinessTests(unittest.TestCase):
    def test_missing_evidence_blocks(self):
        result = checker.assess({})
        self.assertTrue(result["blocked"])
        self.assertEqual(result["effect"], "none")
        self.assertFalse(result["device_commands"])
        self.assertGreaterEqual(len(result["blockers"]), 12)

    def complete_input(self):
        return {**{key: True for key, _ in checker.CHECKS},
                "udc_names": [checker.STOCK_UDC],
                "sunxi_bound_udc": checker.STOCK_UDC, "g1_bound_udc": ""}

    def test_only_complete_attestation_is_reviewable_not_execution_approval(self):
        result = checker.assess(self.complete_input())
        self.assertFalse(result["blocked"])
        self.assertEqual(result["mode"], "offline_review_only")
        self.assertFalse(result["device_commands"])

    def test_wrong_udc_and_competing_gadget_blocks(self):
        data = self.complete_input()
        data["udc_names"] = [checker.STOCK_UDC, "unverified-second-udc"]
        data["g1_bound_udc"] = checker.STOCK_UDC
        result = checker.assess(data)
        self.assertTrue(result["blocked"])
        self.assertEqual(len(result["blockers"]), 2)

    def test_wrong_type_and_untrusted_observations_rejected(self):
        for data in (None, [], "usb", 45):
            with self.assertRaises(ValueError):
                checker.assess(data)
        data = self.complete_input()
        data["separate_device_change_approval"] = "true"  # not boolean
        self.assertTrue(checker.assess(data)["blocked"])

    def test_cli_does_not_echo_secret_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            private = Path(tmp) / "private-snapshot.json"
            private.write_text('{"unique_serial":"DO_NOT_PRINT", "wifi_adb_connected": false}')
            run = subprocess.run([sys.executable, str(SRC), "--snapshot", str(private)],
                                 capture_output=True, text=True, check=True)
            self.assertNotIn("DO_NOT_PRINT", run.stdout)
            self.assertNotIn(str(private), run.stdout)
            self.assertIn('"blocked": true', run.stdout)


if __name__ == "__main__":
    unittest.main()
