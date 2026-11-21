"""Pure text parser fixtures, no device/contact/ADB."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / "usb_readonly_snapshot.py"
spec = importlib.util.spec_from_file_location("usb_readonly_snapshot", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def fixture(udc="4100000.udc-controller", g1="", ffs="0"):
    return "\n".join([
        "== running kernel (do not confuse with port kernel) ==", "4.9.191",
        "== available proc IKCONFIG (existence only) ==", "absent",
        "== UDC(s) ==", udc,
        "== loaded module names ==", "aic8800_bsp", "aic8800_fdrv",
        "== specific gadget ownership (UDC names only; no serial strings) ==",
        "gadget: sunxi", "bound UDC:", udc,
        "function instance names:", "hid_sd.usb0", "ptp_sd.usb0",
        "gadget: g1", "bound UDC:", g1,
        "FunctionFS adb readiness value (not USB handshake proof):", ffs,
        "== USB FunctionFS endpoint directory names (NOT contents) ==", "ep0", "ep1", "ep2",
        "== current daemon presence (process names only, no args) ==", "adbd process count: 1",
        "adbd open FunctionFS ep0 fd count: 1",
        "== module file names (no binaries) ==", "secret=SERIAL_PRIVATE_NEVER_PRINT",
    ])


class OfflineProbeParserTests(unittest.TestCase):
    def test_valid_snapshot_is_not_authorization(self):
        r = mod.parse_report(fixture())
        self.assertTrue(r["stock_kernel_release_seen"])
        self.assertTrue(r["stock_gadget_ownership_verified"])
        self.assertEqual(r["g1_bound_udc"], "")
        self.assertEqual(r["adbd_process_count"], 1)
        self.assertEqual(r["adbd_functionfs_ep0_fd_count"], 1)
        self.assertEqual(r["ffs_adb_ready_attribute"], "0")
        self.assertFalse(r["usb_change_approved"])
        self.assertFalse(r["network_reachability_proven"])
        self.assertNotIn("SERIAL_PRIVATE_NEVER_PRINT", str(r))

    def test_sunxi_config_links_are_allowlisted_without_target_leak(self):
        raw = fixture().replace("gadget: g1", "configuration names and function link targets:\nconfig: c.1\nfunction link: hid_sd.usb0 -> ../../functions/hid_sd.usb0\nfunction link: ffs.adb -> /private/SERIAL_NEVER_PRINT\ngadget: g1")
        r = mod.parse_report(raw)
        self.assertEqual(r["gadget_function_inventory"]["sunxi"]["configs"]["c.1"], ["hid_sd.usb0"])
        self.assertFalse(r["sunxi_ffs_adb_instance_seen"])
        self.assertNotIn("SERIAL_NEVER_PRINT", str(r))

    def test_ffs_instance_is_inventory_not_handoff_permission(self):
        raw = fixture().replace("ptp_sd.usb0", "ptp_sd.usb0\nffs.adb")
        r = mod.parse_report(raw)
        self.assertTrue(r["sunxi_ffs_adb_instance_seen"])
        self.assertFalse(r["usb_change_approved"])

    def test_real_shell_same_line_udc_format(self):
        report = fixture().replace("bound UDC:\n4100000.udc-controller",
                                   "bound UDC: 4100000.udc-controller")
        self.assertTrue(mod.parse_report(report)["stock_gadget_ownership_verified"])

    def test_missing_g1_never_claims_unbound_ready(self):
        report = fixture().replace("gadget: g1\nbound UDC:\n",
                                   "gadget absent: g1\n")
        result = mod.parse_report(report)
        self.assertIsNone(result["g1_bound_udc"])
        self.assertFalse(result["stock_gadget_ownership_verified"])

    def test_daemon_fd_absent_indicates_no_proof_of_usb_init(self):
        r = mod.parse_report(fixture().replace("adbd open FunctionFS ep0 fd count: 1",
                                                "adbd open FunctionFS ep0 fd count: 0"))
        self.assertEqual(r["adbd_functionfs_ep0_fd_count"], 0)
        self.assertEqual(r["adbd_process_count"], 1)

    def test_unobservable_fd_does_not_claim_usb_init(self):
        r = mod.parse_report(fixture().replace("adbd open FunctionFS ep0 fd count: 1",
                                                "adbd open FunctionFS ep0 fd count: unknown"))
        self.assertIsNone(r["adbd_functionfs_ep0_fd_count"])

    def test_wrong_binding_never_success(self):
        r = mod.parse_report(fixture(g1="4100000.udc-controller"))
        self.assertFalse(r["stock_gadget_ownership_verified"])

    def test_unknown_udc_makes_unknown_not_fake(self):
        r = mod.parse_report(fixture(udc="bad!$SECRET"))
        self.assertEqual(r["udc_names"], [])
        self.assertIsNone(r["sunxi_bound_udc"])

    def test_missing_section_fails_closed(self):
        with self.assertRaises(ValueError):
            mod.parse_report(fixture().replace("== current daemon presence (process names only, no args) ==", "other heading"))

    def test_duplicate_gadgets_refused(self):
        with self.assertRaises(ValueError):
            mod.parse_report(fixture().replace("gadget: g1", "gadget: sunxi"))

    def test_cli_only_allowlisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "PRIVATE_SERIAL.txt"
            file.write_text(fixture())
            proc = subprocess.run([sys.executable, str(SRC), str(file)],
                                  text=True, capture_output=True, check=True)
            self.assertNotIn("PRIVATE", proc.stdout)
            self.assertNotIn(str(file), proc.stdout)


if __name__ == "__main__":
    unittest.main()
