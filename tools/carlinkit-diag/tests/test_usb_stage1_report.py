"""Only synthetic JSON fixtures. No device, ADB, network or private data."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / "usb_stage1_report.py"
spec = importlib.util.spec_from_file_location("usb_stage1_report", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def fixture():
    def cmd(stdout="", status=0):
        return {"stdout": stdout, "stderr": "", "status": status}
    # Synthetic counterexample: vendor remote `cat/ls` report missing paths
    # but the host ADB subprocess (incorrectly) reports shell status zero.
    data = {
        "tool": "stock", "target": "SERIAL_SECRET_NEVER_LEAK",
        "cleanup": {"adbStop": cmd(), "disconnect": cmd(), "after": "timeout"},
        "adb": {
            "kernel": cmd("4.9.191"),
            "udc": cmd("\x1b[1;36m4100000.udc-controller\x1b[0m"),
            "mounts": cmd("none /sys/kernel/config configfs rw 0 0\r\n\r\nnone /sys/kernel/debug debugfs rw 0 0"),
            "gadget_names": cmd("\x1b[1;34msunxi\x1b[0m"),
            "sunxi_udc": cmd("4100000.udc-controller"),
            "g1_udc": cmd("cat: can't open '/sys/kernel/config/usb_gadget/g1/UDC': No such file or directory"),
            "ffs_ready": cmd("cat: can't open '/sys/kernel/config/usb_gadget/g1/functions/ffs.adb/ready': No such file or directory"),
            "ffs_endpoint_names": cmd("ls: /dev/usb-ffs/adb: No such file or directory"),
            "g1_adb_link": cmd("ls: /sys/kernel/config/usb_gadget/g1/configs/c.1/ffs.adb: No such file or directory"),
            "adbd_pid": cmd("14971"),
            "adbd_ffs_fd": cmd(""),
            "protocol": {"status": "adb-response", "command": "CNXN"},
            "state": cmd("device"),
        },
    }
    return data


class Stage1ReportTests(unittest.TestCase):
    def test_shell_zero_does_not_turn_missing_path_into_success(self):
        v = mod.snapshot(fixture())
        self.assertTrue(v["kernel_4_9_191"])
        self.assertTrue(v["sole_expected_udc_observed"])
        self.assertTrue(v["stock_sunxi_bound_to_expected_udc"])
        self.assertEqual(v["known_gadget_names"], ["sunxi"])
        self.assertTrue(v["g1_gadget_absent_from_list"])
        self.assertEqual(v["g1_udc_attribute"], "missing_path")
        self.assertEqual(v["ffs_ready"], "missing_path")
        self.assertEqual(v["ffs_endpoint_directory"], "missing_path")
        self.assertEqual(v["g1_configuration_ffs_link"], "missing_path")
        self.assertEqual(v["functionfs_mount"], "not_mounted_at_capture")
        self.assertEqual(v["configfs_mount"], "mounted")
        self.assertEqual(v["adbd_process_count_in_pidof_snapshot"], 1)
        self.assertEqual(v["adbd_ffs_ep0_fd"], "not_observed_not_proof_of_absence")
        self.assertTrue(v["adb_protocol_peer_responded"])
        self.assertTrue(v["adb_transport_reported_device"])
        self.assertFalse(v["immediate_simple_usb_switch_preflight_ready"])
        self.assertTrue(v["temporary_adb_stop_command_succeeded"])
        self.assertFalse(v["daemon_definitely_terminated"])
        self.assertFalse(v["functionfs_kernel_support_disproven"])
        self.assertEqual(v["tcp_5555_after_cleanup"], "timeout")

    def test_missing_reading_fails_closed(self):
        data = fixture()
        del data["adb"]["g1_udc"]
        with self.assertRaises(ValueError):
            mod.snapshot(data)

    def test_unreadable_mounts_no_claim(self):
        data = fixture()
        data["adb"]["mounts"]["stdout"] = ""
        self.assertEqual(mod.snapshot(data)["functionfs_mount"], "unknown")

    def test_malformed_nonblank_mount_line_is_not_treated_as_absence(self):
        data = fixture()
        data["adb"]["mounts"]["stdout"] += "\npartial broken line"
        self.assertEqual(mod.snapshot(data)["functionfs_mount"], "unknown")

    def test_false_healthy_gadget_does_not_pass_without_real_fd_and_readiness(self):
        data = fixture()
        data["adb"]["gadget_names"]["stdout"] = "sunxi\ng1"
        data["adb"]["g1_udc"]["stdout"] = ""
        self.assertFalse(mod.snapshot(data)["immediate_simple_usb_switch_preflight_ready"])

    def test_stderr_or_extra_fields_cannot_leak(self):
        data = fixture()
        data["adb"]["gadget_names"]["stderr"] = "PASSWORD_NEVER_LEAK"
        data["adb"]["extra"] = {"stdout": "SECRET_NEVER_LEAK"}
        output = json.dumps(mod.snapshot(data))
        for value in ("NEVER_LEAK", "14971", "SERIAL_SECRET"):
            self.assertNotIn(value, output)

    def test_cli_outputs_allowlist_only(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "SERIAL_SECRET_NEVER_LEAK.json"
            p.write_text(json.dumps(fixture()), encoding="utf-8")
            result = subprocess.run([sys.executable, str(SRC), str(p)],
                                    capture_output=True, text=True, check=True)
            self.assertNotIn("NEVER_LEAK", result.stdout)
            self.assertFalse(json.loads(result.stdout)["usb_gadget_change_approved"])

    def test_invalid_file_name_not_quoted_on_error(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "SENSITIVE_NEVER_LEAK.json"
            p.write_text("invalid{", encoding="utf-8")
            result = subprocess.run([sys.executable, str(SRC), str(p)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("NEVER_LEAK", result.stderr)


if __name__ == "__main__":
    unittest.main()
