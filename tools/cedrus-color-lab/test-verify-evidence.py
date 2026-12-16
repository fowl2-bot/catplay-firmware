#!/usr/bin/env python3
"""Host-only fail-closed tests for the colour/DMA-BUF/USERPTR evidence verifier."""
import hashlib
import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
VERIFY = HERE / "verify-evidence.py"
spec = importlib.util.spec_from_file_location("verify_color_evidence", VERIFY)
verify = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = verify
spec.loader.exec_module(verify)


def metrics(name):
    return (HERE / "evidence" / f"{name}.metrics").read_text()


class EvidenceVerifierTests(unittest.TestCase):
    def test_archived_metrics_pass(self):
        for name in verify.HASHES:
            with self.subTest(name=name):
                verify.parse_metrics(name, metrics(name))

    def test_userptr_and_dmabuf_require_matching_input_memory(self):
        for name, expected in (("userptr", "input_memory=2"),
                               ("dmabuf", "input_memory=4")):
            with self.subTest(name=name):
                text = metrics(name)
                self.assertIn(expected, text)
                wrong = expected[:-1] + ("4" if expected.endswith("2") else "2")
                self.assertNotEqual(wrong, expected)
                with self.assertRaisesRegex(ValueError, "input_memory"):
                    verify.parse_metrics(name, text.replace(expected, wrong, 1))
                with self.assertRaisesRegex(ValueError, "missing input_memory"):
                    verify.parse_metrics(name, text.replace(expected + "\n", "", 1))
                with self.assertRaisesRegex(ValueError, "duplicate input_memory"):
                    verify.parse_metrics(name, text.replace(expected, expected + "\n" + expected, 1))

    def test_legacy_metrics_accept_absent_input_memory_but_reject_wrong_value(self):
        for name in ("nv12", "rgba"):
            with self.subTest(name=name):
                text = metrics(name)
                self.assertNotIn("input_memory=", text)
                verify.parse_metrics(name, text)
                with self.assertRaisesRegex(ValueError, "input_memory"):
                    verify.parse_metrics(name, "input_memory=4\n" + text)
                verify.parse_metrics(name, "input_memory=1\n" + text)

    def test_provenance_modes_require_capture_index(self):
        for name in ("userptr", "dmabuf"):
            with self.subTest(name=name):
                text = metrics(name)
                missing = text.replace(" capture_index=0\n", "\n", 1)
                self.assertNotEqual(missing, text)
                with self.assertRaisesRegex(ValueError, "missing capture_index"):
                    verify.parse_metrics(name, missing)

    def test_capture_rotation_is_checked(self):
        text = metrics("dmabuf")
        bad = text.replace("frame=0 latency_ms=3 bytes=430 flags=0x4009 capture_index=0",
                           "frame=0 latency_ms=3 bytes=430 flags=0x4009 capture_index=1", 1)
        self.assertNotEqual(bad, text)
        with self.assertRaisesRegex(ValueError, "unexpected capture rotation"):
            verify.parse_metrics("dmabuf", bad)

    def test_corrupt_userptr_frame_must_be_index_zero(self):
        text = metrics("userptr")
        miss = text.replace("frame=0 latency_ms=4 bytes=430 flags=0x4009 capture_index=0",
                            "frame=0 latency_ms=4 bytes=430 flags=0x4009", 1)
        self.assertNotEqual(miss, text)
        with self.assertRaisesRegex(ValueError, "missing capture_index"):
            verify.parse_metrics("userptr", miss)

    def test_corrupt_frame_with_nonzero_capture_index_is_rejected(self):
        intact = (b"\x00\x00\x00\x01\x67" + b"\xaa" * 18 +
                  b"\x00\x00\x00\x01\x68" + b"\xaa" * 3 +
                  b"\x00\x00\x00\x01\x45" + b"\xaa" * 14)
        corrupt = b"\xaa" * 31 + b"\x00\x00\x00\x01\x45" + b"\xaa" * 14
        self.assertEqual(len(intact), 50)
        self.assertEqual(len(corrupt), 50)
        raw = b"".join([intact, corrupt] + [intact] * 6)
        lines = [f"headers={verify.HEADERS.hex()}"]
        for i in range(8):
            lines.append(f"frame={i} latency_ms=1 bytes=50 flags=0x4008 capture_index={i % 4}")
        metrics_text = "\n".join(lines) + "\n"
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            (root / "rgba.h264").write_bytes(raw)
            (root / "rgba.metrics").write_text(metrics_text)
            for name, data in (("rgba.h264", raw), ("rgba.metrics", metrics_text.encode())):
                digest = hashlib.sha256(data).hexdigest()
                (root / f"{name}.sha256").write_text(f"{digest}  {name}\n")
            old_root, old_hash = verify.ROOT, verify.HASHES["rgba"]
            try:
                verify.ROOT = root
                verify.HASHES["rgba"] = hashlib.sha256(raw).hexdigest()
                with self.assertRaisesRegex(ValueError, "corruption outside capture index zero"):
                    verify.read_capture("rgba")
            finally:
                verify.ROOT, verify.HASHES["rgba"] = old_root, old_hash

    def test_cli_runs_offline(self):
        result = subprocess.run([sys.executable, str(VERIFY)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RGBA bitstreams identical across all input memory modes.",
                      result.stdout)


if __name__ == "__main__":
    unittest.main()
