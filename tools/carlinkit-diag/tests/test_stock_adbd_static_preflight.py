"""Fixture-only tests, no private stock image, device, ADB or network."""
import importlib.util
from pathlib import Path
from unittest import mock
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / "stock_adbd_static_preflight.py"
spec = importlib.util.spec_from_file_location("stock_adbd_static_preflight", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def elf_arm():
    data = bytearray(52)
    data[:6] = b"\x7fELF\x01\x01"
    data[18:20] = (40).to_bytes(2, "little")
    return bytes(data)


class ExactStockOfflineTests(unittest.TestCase):
    def test_refuses_arbitrary_or_truncated_source_before_extracting(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "private-stock-rootfs.squashfs"
            source.write_bytes(b"NOT_THE_REAL_ROOTFS")
            with mock.patch.object(mod.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "SHA-256 and size"):
                    mod.extract(source, Path(tmp) / "out")
                run.assert_not_called()

    def test_refuses_private_output_inside_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            source = root / "stock.squashfs"
            source.write_bytes(b"fixture")
            with mock.patch.object(mod, "check_source", return_value=None):
                with self.assertRaisesRegex(ValueError, "Git checkout"):
                    mod.extract(source, root / "dump")

    def test_rejects_non_arm_or_wrong_endian(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "adbd"
            data = bytearray(elf_arm())
            data[5] = 2
            p.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "ELF32"):
                mod.check_arm_elf(p)
            data[5] = 1
            data[18:20] = (62).to_bytes(2, "little")
            p.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "EM_ARM"):
                mod.check_arm_elf(p)
            p.write_bytes(elf_arm())
            self.assertEqual(mod.check_arm_elf(p)["machine"], "EM_ARM")

    def test_allowlisted_markers_are_not_claims_about_program_behavior(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp) / "adbd"
            s = Path(tmp) / "init"
            a.write_bytes(elf_arm() + b"/sys/kernel/config/usb_gadget/g1/UDC" + b"SENSITIVE_UNKNOWN")
            s.write_bytes(b"#! /bin/sh\nSERIAL_SECRET\n")
            result = mod.allowlisted_evidence(a, s)
            self.assertTrue(result["adbd_allowlisted_marker_presence"]["usb_g1_udc"])
            self.assertFalse(result["adbd_allowlisted_marker_presence"]["usb_ffs_ep0"])
            self.assertFalse(result["runtime_binding_proven"])
            self.assertFalse(result["concurrent_usb_tcp_proven"])
            self.assertNotIn("SENSITIVE", json.dumps(result))
            self.assertNotIn("SERIAL", json.dumps(result))

    def test_mock_unsquashfs_selective_extraction_private_and_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.img"
            source.write_bytes(b"FAKE_CONTENT_ONLY")
            out = root / "extract"
            commands = []
            def fake_run(argv, **kwargs):
                commands.append(list(argv))
                (out / "bin").mkdir()
                (out / "etc/init.d").mkdir(parents=True)
                (out / "bin/adbd").write_bytes(elf_arm() + b"/dev/usb-ffs/adb/ep0")
                (out / "etc/init.d/adbd").write_text("#!/bin/sh\n", encoding="utf-8")
                return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
            with mock.patch.object(mod, "check_source", return_value=None), \
                 mock.patch.object(mod.shutil, "which", return_value="/usr/bin/unsquashfs"), \
                 mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
                result = mod.extract(source, out)
            self.assertEqual(commands[0][-2:], ["bin/adbd", "etc/init.d/adbd"])
            self.assertEqual((out / "bin/adbd").stat().st_mode & 0o777, 0o600)
            self.assertEqual(out.stat().st_mode & 0o777, 0o700)
            self.assertTrue(result["adbd_allowlisted_marker_presence"]["usb_ffs_ep0"])
            self.assertFalse(result["configfs_change_approved"])

    def test_failed_extract_does_not_leave_partial_private_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.img"
            source.write_bytes(b"FAKE_CONTENT_ONLY")
            out = root / "private"
            def fake_run(argv, **kwargs):
                (out / "partial").write_text("opaque", encoding="utf-8")
                return subprocess.CompletedProcess(argv, 1, stdout="unsafe", stderr="unsafe")
            with mock.patch.object(mod, "check_source", return_value=None), \
                 mock.patch.object(mod.shutil, "which", return_value="/usr/bin/unsquashfs"), \
                 mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
                with self.assertRaisesRegex(ValueError, "selective extraction failed"):
                    mod.extract(source, out)
            self.assertFalse(out.exists())

    def test_cli_invalid_source_fails_without_disclosing_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "SENSITIVE_SERIAL_KEY.txt"
            source.write_text("not exact", encoding="utf-8")
            result = subprocess.run([sys.executable, str(SRC), "--rootfs", str(source),
                                     "--out-dir", str(Path(tmp) / "out")],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("SENSITIVE_SERIAL_KEY", result.stderr)


if __name__ == "__main__":
    unittest.main()
