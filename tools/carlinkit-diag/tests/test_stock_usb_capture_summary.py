import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / "stock_usb_capture_summary.py"
spec = importlib.util.spec_from_file_location("stock_usb_capture_summary", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class CaptureSummaryTests(unittest.TestCase):
    def test_aggregates_only_past_data_no_private_fields(self):
        with tempfile.TemporaryDirectory() as dirpath:
            d = Path(dirpath)
            fixtures = [
                {"target": "SECRET_PRIVATE_SERIAL_ABC", "adb": {
                    "modules": {"stdout": "aic8800_bsp 123 0 - Live 0x0\n"},
                    "mounts": {"stdout": "none /sys/kernel/config configfs rw 0 0\n"
                             "none /dev/usb-ffs/adb functionfs rw 0 0\n"}}},
                {"target": "SECRET_PRIVATE_SERIAL_DEF", "adb": {
                    "modules": {"stdout": "aic8800_fdrv 123 0 - Live 0x0\n"},
                    "mounts": {"stdout": "/dev/root / squashfs ro 0 0\n"}}},
            ]
            for i, raw in enumerate(fixtures):
                (d / f"v851se-adb-{i}.json").write_text(json.dumps(raw))
            result = mod.summarize_reports(sorted(d.glob("*.json")))
            self.assertEqual(result["module_snapshots"], 2)
            self.assertEqual(result["configfs_mount_snapshots"], 1)
            self.assertEqual(result["functionfs_mount_snapshots"], 1)
            self.assertEqual(result["known_loaded_modules"], ["aic8800_bsp", "aic8800_fdrv"])
            self.assertNotIn("SECRET_PRIVATE_SERIAL", str(result))
            cli = subprocess.run([sys.executable, str(SRC), str(d)],
                                 capture_output=True, text=True, check=True)
            self.assertNotIn("SECRET_PRIVATE_SERIAL", cli.stdout)
            self.assertNotIn(str(d), cli.stdout)

    def test_unknown_modules_not_printed(self):
        with tempfile.TemporaryDirectory() as dirpath:
            path = Path(dirpath) / "test.json"
            path.write_text(json.dumps({"adb": {"modules": {"stdout":
                "UNIQUE_DEVICE_PRIVATE_MODULE 122 0 - Live 0x0\n"
                "g_serial 122 0 - Live 0x0\n"}}}))
            result = mod.summarize_reports([path])
            self.assertEqual(result["unclassified_module_names_omitted"], 2)
            self.assertEqual(result["gadget_module_snapshots"], 1)
            self.assertNotIn("UNIQUE_DEVICE_PRIVATE_MODULE", str(result))

    def test_schema_failure_is_non_leaking(self):
        with tempfile.TemporaryDirectory() as dirpath:
            path = Path(dirpath) / "v851se-adb-SECRET.json"
            path.write_text('{"unexpected":"SERIAL_SECRET"}')
            result = subprocess.run([sys.executable, str(SRC), str(dirpath)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("SERIAL_SECRET", result.stderr)
            self.assertNotIn("SECRET", result.stderr)


if __name__ == "__main__":
    unittest.main()
