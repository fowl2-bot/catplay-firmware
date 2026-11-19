"""Pure-memory tests: no USB, Linux gadget, clock sleep, ADB or network."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "usb_gadget_rollback_model.py"
spec = importlib.util.spec_from_file_location("usb_gadget_rollback_model", SOURCE)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class USBRollbackModelTests(unittest.TestCase):
    def ready(self):
        state = mod.MockUSB(ffs_ready=True)
        self.assertTrue(state.arm())
        self.assertTrue(state.begin())
        return state

    def test_pure_mock_refuses_unarmed_switch(self):
        state = mod.MockUSB(ffs_ready=True)
        self.assertFalse(state.begin())
        self.assertFalse(state.bind_adb())
        self.assertEqual(state.owner, "sunxi")

    def test_unproven_wifi_and_ffs_refuse(self):
        self.assertFalse(mod.MockUSB(wifi_alive=False).arm())
        state = mod.MockUSB(ffs_ready=False)
        self.assertTrue(state.arm())
        self.assertFalse(state.begin())
        self.assertEqual(state.owner, "sunxi")

    def test_finite_timeout_and_independent_timeout_model(self):
        state = self.ready()
        self.assertTrue(state.bind_adb())
        self.assertEqual(state.owner, "g1")
        state.elapse(29)
        self.assertEqual(state.owner, "g1")
        self.assertTrue(state.elapse(1))
        self.assertEqual(state.owner, "sunxi")
        self.assertFalse(state.watchdog_armed)
        self.assertIn("unverified_on_host", state.outcome)

    def test_failed_usb_claim_restores_mock_stock(self):
        state = self.ready()
        self.assertFalse(state.bind_adb(driver_bind_fails=True))
        self.assertTrue(state.elapse(31))
        self.assertEqual(state.owner, "sunxi")

    def test_vendor_adbd_claim_race_restores_mock_stock(self):
        state = self.ready()
        self.assertFalse(state.bind_adb(daemon_autoclaimed=True))
        self.assertEqual(state.outcome, "unexpected_binder_race")
        self.assertTrue(state.elapse(31))
        self.assertEqual(state.owner, "sunxi")

    def test_watchdog_independent_of_wifi_in_model(self):
        state = self.ready()
        self.assertTrue(state.bind_adb())
        state.wifi_alive = False
        self.assertTrue(state.elapse(31))
        self.assertEqual(state.owner, "sunxi")
        self.assertFalse(state.wifi_alive)  # rollback doesn't cure TCP ADB

    def test_unknown_gadget_never_unbound(self):
        state = self.ready()
        state.owner = "vendor_rebound"
        self.assertFalse(state.elapse(31))
        self.assertEqual(state.owner, "vendor_rebound")
        self.assertIn("manual_recovery", state.outcome)

    def test_stock_rebind_failure_needs_manual_recovery(self):
        state = self.ready()
        state.bind_adb()
        self.assertFalse(state.rollback(fail_stock_rebind=True))
        self.assertEqual(state.owner, "")
        self.assertTrue(state.watchdog_armed)

    def test_function_order_corruption_blocks_success(self):
        state = self.ready()
        state.bind_adb()
        self.assertFalse(state.rollback(reorder_stock=True))
        self.assertEqual(state.owner, "sunxi")
        self.assertIn("manual_recovery", state.outcome)

    def test_watchdog_failure_is_not_hidden_by_virtual_time(self):
        state = self.ready()
        state.bind_adb()
        state.watchdog_armed = False  # watchdog itself died
        self.assertIsNone(state.elapse(31))
        self.assertEqual(state.owner, "g1")
        self.assertFalse(state.rollback())
        self.assertIn("manual_recovery", state.outcome)

    def test_cli_cannot_perform_device_actions(self):
        proc = subprocess.run([sys.executable, str(SOURCE)], capture_output=True,
                              text=True, check=True)
        self.assertIn('"hardware_safety_proven": false', proc.stdout)
        self.assertIn('"mode": "pure_memory_simulation_no_device_access"', proc.stdout)
        self.assertIn('"host_crash_timeout"', proc.stdout)


if __name__ == "__main__":
    unittest.main()
