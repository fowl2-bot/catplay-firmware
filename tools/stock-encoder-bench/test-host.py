#!/usr/bin/env python3
"""Host tests for the standalone stock-dongle x264 CPU baseline harness.

Offline only. Compiles and runs the harness when x264 development files are
available; otherwise skips the compile/run cases and still validates the source
contract. No device access, no vendor binaries.
"""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SOURCE = HERE / "x264-smoke.c"
CHECKER = HERE.parent / "cedrus-smoke" / "check-output.py"


def _have_x264():
    return shutil.which("cc") and subprocess.run(
        ["pkg-config", "--exists", "x264"], capture_output=True).returncode == 0


def _have_ffmpeg():
    return shutil.which("ffmpeg") and shutil.which("ffprobe")


@unittest.skipUnless(_have_x264(), "x264 development files not available")
class CompileAndRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.bin = pathlib.Path(cls.tmp.name) / "x264-smoke"
        cflags = subprocess.run(["pkg-config", "--cflags", "x264"],
                                capture_output=True, text=True, check=True).stdout.split()
        libs = subprocess.run(["pkg-config", "--libs", "x264"],
                              capture_output=True, text=True, check=True).stdout.split()
        subprocess.run(["cc", "-O2", "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "-pedantic", str(SOURCE), "-o", str(cls.bin), *cflags, *libs],
                       check=True, timeout=120)

    def run_smoke(self, *args, stdout=subprocess.PIPE):
        return subprocess.run([str(self.bin), *args], capture_output=True,
                              stdout=stdout, timeout=30)

    def test_usage_rejects_arg(self):
        r = self.run_smoke("unexpected")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, b"")
        self.assertIn(b"usage:", r.stderr)

    def test_broken_pipe(self):
        p = subprocess.Popen([str(self.bin)], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
        assert p.stdout is not None
        p.stdout.close()
        _, stderr = p.communicate(timeout=30)
        self.assertEqual(p.returncode, 1, stderr)

    @unittest.skipUnless(_have_ffmpeg(), "ffmpeg/ffprobe not available")
    def test_encode_and_decode(self):
        out = pathlib.Path(self.tmp.name) / "cpu.h264"
        metrics = pathlib.Path(self.tmp.name) / "cpu.metrics"
        with out.open("wb") as stdout, metrics.open("wb") as stderr:
            r = subprocess.run([str(self.bin)], stdout=stdout, stderr=stderr, timeout=60)
        self.assertEqual(r.returncode, 0, metrics.read_text())
        self.assertGreater(out.stat().st_size, 0)
        text = metrics.read_text()
        for field in ("backend=x264", "width=320", "height=240", "threads=1",
                      "gop=1", "qp=26", "fps=10/1", "setup_us=",
                      "frames=8", "maxrss_kib=", "status=unverified"):
            self.assertIn(field, text)
        # Per-frame latency lines for all 8 frames.
        for i in range(8):
            self.assertIn(f"frame={i} latency_us=", text)

        sys.path.insert(0, str(CHECKER.parent))
        try:
            import importlib
            mod = importlib.import_module("check-output")
        finally:
            sys.path.pop(0)
        result = mod.check(out, require_idr=True)
        self.assertEqual(result["status"], "decoded_fixture_pass")
        self.assertEqual(result["frames"], 8)
        self.assertEqual(result["width"], 320)
        self.assertEqual(result["height"], 240)
        self.assertEqual(result["idr_nals"], 8)
        self.assertEqual(result["key_frames"], 8)
        self.assertTrue(all(m <= 12 for m in result["luma_mae_by_frame"]))
        self.assertTrue(all(m <= 8 for m in result["chroma_mae_by_frame"]))


class SourceContractTests(unittest.TestCase):
    def test_source_contract(self):
        s = SOURCE.read_text()
        # Fixed fixture/encoding contract from issue #819.
        for needle in ("W=320", "H=240", "FRAMES=8", "QP=26",
                       "X264_CSP_NV12", "p.i_fps_num=10", "p.i_fps_den=1",
                       "p.i_threads=1", "p.b_sliced_threads=0",
                       "p.i_keyint_min=1", "p.i_keyint_max=1",
                       "p.rc.i_lookahead=0", "p.rc.i_rc_method=X264_RC_CQP",
                       "p.b_repeat_headers=1", "p.b_annexb=1",
                       "p.i_log_level=X264_LOG_ERROR",
                       "X264_TYPE_IDR", "clock_gettime(CLOCK_MONOTONIC"):
            self.assertIn(needle, s, needle)
        # No vendor/private library linkage or device access.
        for forbidden in ("libaw", "libax", "libg1", "/dev/video",
                          "ioctl(", "cedrus", "g1_venc", "mpi_"):
            self.assertNotIn(forbidden.lower(), s.lower(), forbidden)
        # Reports init/per-frame/wall/CPU/RSS.
        for field in ("setup_us=", "latency_us=", "wall_us=", "user_us=",
                      "sys_us=", "maxrss_kib="):
            self.assertIn(field, s)

    def test_readme_mentions_readiness_and_abi(self):
        readme = (HERE / "README.md").read_text().lower()
        for needle in ("elf", "arm", "mips", "tmpfs", "boot/flash changes",
                       "independent", "irq", "memory"):
            self.assertIn(needle, readme, needle)


if __name__ == "__main__":
    unittest.main()
