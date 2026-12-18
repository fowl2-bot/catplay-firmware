#!/usr/bin/env python3
"""Host-only regression for diagnose-buffer-index.py.

Synthetic captures exercise clean rotation, damage confined to one capture
index (including a nonzero index), multi-index damage, gzip input and
fail-closed parsing. Pinned in-repo evidence is re-diagnosed to keep the
archived buffer-index findings reproducible without a device.
"""
import gzip
import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TOOL = HERE / "diagnose-buffer-index.py"
spec = importlib.util.spec_from_file_location("buffer_index", TOOL)
diag = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = diag
spec.loader.exec_module(diag)


def nal(kind, payload=b"\x00"):
    ref_idc = 3 if kind in (5, 7, 8) else 2
    return b"\x00\x00\x00\x01" + bytes([(ref_idc << 5) | kind]) + payload


def clean_packet():
    return nal(7, b"\x4d") + nal(8, b"\xce") + nal(5, b"\x88")


def damaged_packet(repeated_bytes, word=b"\x35\x01"):
    return word * (repeated_bytes // 2) + b"\xaa" * 12


def write_case(directory, packets, indexes, omit_index=False, truncate=0):
    capture = b"".join(packets)
    metrics = ["driver=cedrus card=cedrus-enc",
               "headers=00000001674d40"]
    for frame, (packet, index) in enumerate(zip(packets, indexes)):
        row = (f"frame={frame} latency_ms=1 bytes={len(packet)} flags=0x4009")
        if not omit_index:
            row += f" capture_index={index}"
        metrics.append(row)
    capture_path = directory / "capture.h264"
    metrics_path = directory / "metrics.txt"
    capture_path.write_bytes(capture[:len(capture) - truncate])
    metrics_path.write_text("\n".join(metrics) + "\n")
    return capture_path, metrics_path


class BufferIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)

    def diagnose(self, packets, indexes, **kwargs):
        capture, metrics = write_case(self.dir, packets, indexes, **kwargs)
        return diag.summarize(diag.read_capture(capture), diag.parse_metrics(metrics))

    def test_clean_rotation(self):
        summary = self.diagnose([clean_packet()] * 12, [0, 1, 2, 3] * 3)
        self.assertEqual(summary["damaged_indexes"], [])
        self.assertEqual(summary["capture_indexes"], [0, 1, 2, 3])
        self.assertEqual(summary["rotation"]["period"], 4)
        self.assertTrue(summary["rotation"]["periodic"])
        self.assertEqual(summary["verdict"], "clean")

    def test_damage_confined_to_index_zero(self):
        packets = [clean_packet(), clean_packet(),
                   damaged_packet(60), clean_packet(),
                   damaged_packet(60), clean_packet()]
        summary = self.diagnose(packets, [0, 1, 0, 2, 0, 3])
        self.assertEqual(summary["damaged_indexes"], [0])
        self.assertEqual(summary["intact_indexes"], [1, 2, 3])
        self.assertEqual(summary["indexes"][0]["damaged"], 2)
        self.assertEqual(summary["indexes"][0]["repeat_prefix_bytes"], [60])
        self.assertIn("buffer-index-specific", summary["verdict"])

    def test_damage_at_nonzero_index_is_not_misattributed(self):
        packets = [clean_packet(), damaged_packet(30), clean_packet(), clean_packet()]
        summary = self.diagnose(packets, [0, 2, 1, 3])
        self.assertEqual(summary["damaged_indexes"], [2])
        self.assertEqual(summary["indexes"][2]["repeat_prefix_bytes"], [30])

    def test_multiple_damaged_indexes(self):
        packets = [damaged_packet(28), damaged_packet(32), clean_packet()]
        summary = self.diagnose(packets, [0, 1, 2])
        self.assertEqual(summary["damaged_indexes"], [0, 1])
        self.assertEqual(summary["verdict"], "corruption across capture indexes [0, 1]")

    def test_missing_capture_index_is_rejected(self):
        capture, metrics = write_case(self.dir, [clean_packet()], [0], omit_index=True)
        with self.assertRaisesRegex(ValueError, "capture_index"):
            diag.parse_metrics(metrics)

    def test_size_mismatch_is_rejected(self):
        capture, metrics = write_case(self.dir, [clean_packet()] * 2, [0, 1], truncate=1)
        with self.assertRaisesRegex(ValueError, "account for the capture"):
            diag.summarize(diag.read_capture(capture), diag.parse_metrics(metrics))

    def test_gzip_capture(self):
        capture = clean_packet() * 2
        plain = self.dir / "capture.h264"
        plain.write_bytes(capture)
        packed = self.dir / "capture.h264.gz"
        packed.write_bytes(gzip.compress(capture))
        self.assertEqual(diag.read_capture(plain), diag.read_capture(packed))

    def test_cli_exit_status(self):
        clean, clean_metrics = write_case(self.dir, [clean_packet()], [0])
        run = subprocess.run([sys.executable, str(TOOL), str(clean), str(clean_metrics)],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("verdict: clean", run.stdout)
        bad, bad_metrics = write_case(self.dir, [damaged_packet(60)], [0])
        run = subprocess.run([sys.executable, str(TOOL), str(bad), str(bad_metrics)],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 1)
        self.assertIn("damaged=1", run.stdout)
        run = subprocess.run([sys.executable, str(TOOL), str(bad), str(self.dir / "missing")],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 2)

    def test_archived_dashboard_evidence(self):
        lab = ROOT / "tools/cedrus-dashboard-lab/evidence"
        summary = diag.summarize(
            diag.read_capture(lab / "two-nv12.h264.gz"),
            diag.parse_metrics(lab / "two-nv12.metrics"))
        self.assertEqual(summary["damaged_indexes"], [0])
        self.assertEqual(summary["indexes"][0]["damaged"], 45)
        self.assertEqual(summary["indexes"][0]["repeat_prefix_bytes"], [60])
        self.assertEqual(summary["indexes"][1]["damaged"], 0)
        self.assertEqual(summary["indexes"][1]["intact"], 45)

    def test_archived_color_evidence(self):
        lab = ROOT / "tools/cedrus-color-lab/evidence"
        summary = diag.summarize(
            diag.read_capture(lab / "userptr.h264"),
            diag.parse_metrics(lab / "userptr.metrics"))
        self.assertEqual(summary["damaged_indexes"], [0])
        self.assertEqual(summary["indexes"][0]["damaged"], 2)
        self.assertEqual(summary["indexes"][0]["repeat_prefix_bytes"], [30])
        self.assertEqual(summary["intact_indexes"], [1, 2, 3])

    def test_archived_fixed_evidence_is_clean(self):
        lab = ROOT / "tools/cedrus-driver-tests/evidence/2026-12-11-guard-iova"
        summary = diag.summarize(
            diag.read_capture(lab / "p0-capture.h264"),
            diag.parse_metrics(lab / "p0-metrics.txt"))
        self.assertEqual(summary["damaged_indexes"], [])
        self.assertEqual(summary["indexes"][0]["intact"], 4)
        self.assertEqual(summary["indexes"][1]["intact"], 4)


if __name__ == "__main__":
    unittest.main()
