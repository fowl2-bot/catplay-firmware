#!/usr/bin/env python3
"""Host tests for the standalone stock-dongle x264 CPU baseline harness.

Offline only. Validates the deterministic fixture against the C fixture dumper
and #813 scene, tests benchmark metric parsing, and compiles/runs the x264
harness when x264 development files are available. No device access, no vendor
binaries.
"""
import copy
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SOURCE = HERE / "x264-smoke.c"
FIXTURE_H = HERE / "fixture.h"
FIXTURE_DUMP = HERE / "fixture-dump.c"
FIXTURE_PY = HERE / "fixture.py"
BENCHMARK_PY = HERE / "benchmark.py"
CHECKER = HERE.parent / "cedrus-smoke" / "check-output.py"
EXPECTED_FIXTURE_SHA256 = \
    "73e2ab569149bfd304a3744456994228ae4c5097e43d21cc07ab8bf1127662a4"

if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import benchmark  # noqa: E402
import fixture  # noqa: E402

SAMPLE_METRICS = (
    "backend=x264 build=164 width=320 height=240 threads=1 gop=1 qp=26 fps=10/1\n"
    "setup_us=1234\n"
    + "".join(f"frame={i} latency_us={100 + i} bytes={500 + i}\n"
              for i in range(8))
    + "frames=8 encoded_bytes=4028 wall_us=2500 user_us=2000 sys_us=100 "
      "maxrss_kib=4096 status=unverified\n"
)


def _have_x264():
    return shutil.which("cc") and subprocess.run(
        ["pkg-config", "--exists", "x264"], capture_output=True).returncode == 0


def _have_ffmpeg():
    return shutil.which("ffmpeg") and shutil.which("ffprobe")


class FixtureContractTests(unittest.TestCase):
    def test_pinned_manifest(self):
        manifest = fixture.manifest()
        self.assertEqual(manifest["format"], "nv12")
        self.assertEqual(manifest["width"], 320)
        self.assertEqual(manifest["height"], 240)
        self.assertEqual(manifest["frames"], 8)
        self.assertEqual(manifest["frame_bytes"], 115200)
        self.assertEqual(manifest["total_bytes"], 921600)
        self.assertEqual(manifest["sha256"], EXPECTED_FIXTURE_SHA256)
        self.assertEqual(manifest["sha256"], fixture.EXPECTED_SHA256)
        self.assertEqual(len(manifest["frame_sha256"]), 8)
        self.assertEqual(manifest["contract"]["qp"], 26)
        self.assertTrue(manifest["contract"]["all_idr"])

    def test_generation_is_deterministic(self):
        self.assertEqual(fixture.fixture_bytes(), fixture.fixture_bytes())
        self.assertEqual(len(fixture.fixture_bytes()), fixture.TOTAL_BYTES)
        with self.assertRaises(ValueError):
            fixture.frame_bytes(8)

    def test_cli_out_manifest_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            raw = root / "fixture.nv12"
            manifest_path = root / "fixture.json"
            subprocess.run([sys.executable, str(FIXTURE_PY), "--out", str(raw),
                            "--manifest", str(manifest_path)],
                           check=True, capture_output=True, timeout=30)
            self.assertEqual(raw.read_bytes(), fixture.fixture_bytes())
            written = json.loads(manifest_path.read_text())
            self.assertEqual(written["sha256"], EXPECTED_FIXTURE_SHA256)
            ok = subprocess.run([sys.executable, str(FIXTURE_PY), "--verify",
                                 str(raw)], capture_output=True, text=True,
                                timeout=30)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            corrupt = raw.read_bytes()[:-1] + b"\x00"
            raw.write_bytes(corrupt)
            bad = subprocess.run([sys.executable, str(FIXTURE_PY), "--verify",
                                  str(raw)], capture_output=True, text=True,
                                 timeout=30)
            self.assertEqual(bad.returncode, 1)
            self.assertIn("fixture verify failed", bad.stderr)

    @unittest.skipUnless(shutil.which("cc"), "C compiler not available")
    def test_c_fixture_dump_matches_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp) / "fixture-dump"
            subprocess.run(["cc", "-O2", "-std=c11", "-Wall", "-Wextra",
                            "-Werror", "-pedantic", str(FIXTURE_DUMP),
                            "-o", str(binary)], check=True, timeout=120)
            dumped = subprocess.run([str(binary)], capture_output=True,
                                    check=True, timeout=30).stdout
        self.assertEqual(dumped, fixture.fixture_bytes())
        self.assertEqual(hashlib.sha256(dumped).hexdigest(),
                         EXPECTED_FIXTURE_SHA256)


class MetricContractTests(unittest.TestCase):
    def test_parse_valid_metrics(self):
        parsed = benchmark.parse_metrics(SAMPLE_METRICS)
        self.assertEqual(parsed["x264_build"], 164)
        self.assertEqual(parsed["width"], 320)
        self.assertEqual(parsed["setup_us"], 1234)
        self.assertEqual(parsed["frame_latency_us"], list(range(100, 108)))
        self.assertEqual(parsed["frame_bytes"], list(range(500, 508)))
        self.assertEqual(parsed["encoded_bytes"], 4028)
        self.assertEqual(parsed["maxrss_kib"], 4096)
        self.assertEqual(parsed["status"], "unverified")

    def test_parse_rejects_contract_drift(self):
        bad_cases = [
            SAMPLE_METRICS.replace("qp=26", "qp=25"),
            SAMPLE_METRICS.replace("threads=1", "threads=2"),
            SAMPLE_METRICS.replace("fps=10/1", "fps=30/1"),
            SAMPLE_METRICS.replace("frame=7 latency_us=107 bytes=507\n", ""),
            SAMPLE_METRICS.replace("status=unverified", "status=pass"),
            SAMPLE_METRICS + "unexpected=1\n",
        ]
        for text in bad_cases:
            with self.assertRaises(ValueError):
                benchmark.parse_metrics(text)

    def test_summarize_runs(self):
        first = benchmark.parse_metrics(SAMPLE_METRICS)
        second = copy.deepcopy(first)
        second["setup_us"] = 1300
        summary = benchmark.summarize([first, second])
        self.assertEqual(summary["setup_us"],
                         {"min": 1234, "median": 1267.0, "max": 1300})
        self.assertEqual(len(summary["per_frame_latency_us"]), 8)
        self.assertEqual(summary["per_frame_latency_us"][0]["min"], 100)
        with self.assertRaises(ValueError):
            benchmark.summarize([])

    def test_benchmark_cli_help(self):
        r = subprocess.run([sys.executable, str(BENCHMARK_PY), "--help"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        for option in ("--out-dir", "--runs", "--x264-cflags", "--x264-libs",
                       "--require-decode"):
            self.assertIn(option, r.stdout)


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
        header = FIXTURE_H.read_text()
        dump = FIXTURE_DUMP.read_text()
        for needle in ("FIXTURE_W = 320", "FIXTURE_H = 240",
                       "FIXTURE_FRAMES = 8", "fixture_luma",
                       "fixture_fill_nv12"):
            self.assertIn(needle, header, needle)
        # Fixed fixture/encoding contract from issue #819.
        for needle in ("#include \"fixture.h\"", "W=FIXTURE_W", "H=FIXTURE_H",
                       "FRAMES=FIXTURE_FRAMES", "QP=26",
                       "X264_CSP_NV12", "p.i_fps_num=10", "p.i_fps_den=1",
                       "p.i_threads=1", "p.b_sliced_threads=0",
                       "p.i_keyint_min=1", "p.i_keyint_max=1",
                       "p.rc.i_lookahead=0", "p.rc.i_rc_method=X264_RC_CQP",
                       "p.b_repeat_headers=1", "p.b_annexb=1",
                       "p.i_log_level=X264_LOG_ERROR",
                       "X264_TYPE_IDR", "clock_gettime(CLOCK_MONOTONIC"):
            self.assertIn(needle, s, needle)
        # No vendor/private library linkage or device access.
        combined = (s + header + dump).lower()
        for forbidden in ("libaw", "libax", "libg1", "/dev/video",
                          "ioctl(", "cedrus", "g1_venc", "mpi_"):
            self.assertNotIn(forbidden, combined, forbidden)
        # Reports init/per-frame/wall/CPU/RSS.
        for field in ("setup_us=", "latency_us=", "wall_us=", "user_us=",
                      "sys_us=", "maxrss_kib="):
            self.assertIn(field, s)

    def test_readme_mentions_readiness_and_abi(self):
        readme = (HERE / "README.md").read_text().lower()
        for needle in ("elf", "arm", "mips", "tmpfs", "boot/flash changes",
                       "independent", "irq", "memory", "fixture.py",
                       "benchmark.py", "sha-256"):
            self.assertIn(needle, readme, needle)


if __name__ == "__main__":
    unittest.main()
