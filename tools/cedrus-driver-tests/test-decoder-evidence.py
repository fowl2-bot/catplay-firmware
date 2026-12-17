#!/usr/bin/env python3
"""Host-only fail-closed tests for verify-decoder-evidence.py.

No device, kernel, ffmpeg or libavcodec is used. Synthetic mutations of one
small archived probe exercise manifest, hash, metrics, SPS and report checks;
the full archived evidence set is also verified through the CLI.
"""
import copy
import hashlib
import importlib.util
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
TOOL = HERE / "verify-decoder-evidence.py"
spec = importlib.util.spec_from_file_location("decoder_evidence", TOOL)
verify = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = verify
spec.loader.exec_module(verify)

BASE = HERE / "evidence/2026-12-11-create-bufs"
P0_CAPTURE = "p0-capture.h264"
P0_METRICS = "p0-metrics.txt"


class DecoderEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)
        shutil.copyfile(BASE / P0_CAPTURE, self.dir / P0_CAPTURE)
        shutil.copyfile(BASE / P0_METRICS, self.dir / P0_METRICS)
        matrix = json.loads((BASE / "verified-matrix.json").read_text())
        self.probe = copy.deepcopy(matrix["probes"]["p0"])

    def check(self, probe=None, **kwargs):
        return verify.verify_probe(probe or self.probe,
                                   self.dir / P0_CAPTURE,
                                   self.dir / P0_METRICS, "synthetic")

    def mutate_probe(self, fn):
        probe = copy.deepcopy(self.probe)
        fn(probe)
        return probe

    def test_archived_probe_passes(self):
        self.assertIn("PASS synthetic: 8 all-IDR 800x480 frames", self.check())

    def test_capture_hash_mismatch_is_rejected(self):
        data = bytearray((self.dir / P0_CAPTURE).read_bytes())
        data[-1] ^= 1
        (self.dir / P0_CAPTURE).write_bytes(data)
        with self.assertRaisesRegex(ValueError, "capture hash mismatch"):
            self.check()

    def test_metrics_hash_and_size_mismatch_are_rejected(self):
        text = (self.dir / P0_METRICS).read_text()
        (self.dir / P0_METRICS).write_text(text + "\n")
        with self.assertRaisesRegex(ValueError, "metrics_sha256 mismatch"):
            self.check()
        probe = self.mutate_probe(lambda p: p.update(capture_bytes=p["capture_bytes"] + 1))
        with self.assertRaisesRegex(ValueError, "capture_bytes"):
            self.check(probe)

    def test_report_frame_count_must_match_metrics(self):
        probe = self.mutate_probe(lambda p: p["decode"].update(frames=7))
        with self.assertRaisesRegex(ValueError, "report frames"):
            self.check(probe)

    def test_sps_geometry_must_match_reported_dimensions(self):
        probe = self.mutate_probe(lambda p: p["decode"]["dims"].update(w=802))
        with self.assertRaisesRegex(ValueError, "SPS geometry"):
            self.check(probe)

    def test_negative_control_and_patch_counts_fail_closed(self):
        probe = self.mutate_probe(lambda p: p["negative_control"].update(rejected=False))
        with self.assertRaisesRegex(ValueError, "negative control not rejected"):
            self.check(probe)
        probe = self.mutate_probe(
            lambda p: p["negative_control"].update(frames_decoded=8))
        with self.assertRaisesRegex(ValueError, "negative control frame count"):
            self.check(probe)
        probe = self.mutate_probe(lambda p: p["decode"].update(matched_patches="63/64"))
        with self.assertRaisesRegex(ValueError, "matched_patches"):
            self.check(probe)

    def test_capture_must_be_annexb_sps_pps_idr(self):
        capture = (self.dir / P0_CAPTURE).read_bytes()
        # Drop the PPS start code in packet 0 and keep the recorded metrics.
        broken = capture.replace(b"\x00\x00\x00\x01\x68", b"\x00\x00\x00\x01\x61", 1)
        probe = self.mutate_probe(
            lambda p: p.update(capture_sha256=hashlib.sha256(broken).hexdigest()))
        (self.dir / P0_CAPTURE).write_bytes(broken)
        with self.assertRaisesRegex(ValueError, "NAL types"):
            self.check(probe)

    def test_manifest_rejects_tamper_missing_and_unlisted(self):
        (self.dir / "SHA256SUMS").write_text(
            f"{hashlib.sha256((self.dir / P0_CAPTURE).read_bytes()).hexdigest()}  {P0_CAPTURE}\n"
            f"{hashlib.sha256((self.dir / P0_METRICS).read_bytes()).hexdigest()}  {P0_METRICS}\n")
        self.assertEqual(verify.verify_manifest(self.dir), 2)
        (self.dir / "extra.txt").write_text("extra\n")
        with self.assertRaisesRegex(ValueError, "unlisted file"):
            verify.verify_manifest(self.dir)
        (self.dir / "extra.txt").unlink()
        (self.dir / P0_CAPTURE).write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            verify.verify_manifest(self.dir)
        (self.dir / P0_CAPTURE).unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            verify.verify_manifest(self.dir)

    def test_cli_verifies_archived_evidence(self):
        result = subprocess.run([sys.executable, str(TOOL), "--quiet"],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PASS decoded-evidence: 20 checks passed", result.stdout)


if __name__ == "__main__":
    unittest.main()
