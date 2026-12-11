#!/usr/bin/env python3
"""Host-only regression: plan math, compile, and fixture compatibility."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
HEADERS = HERE.parent / "cedrus-headers"
BASE = HERE / "evidence/2026-12-10/bench.c"
PATCH = HERE / "rgba-tail-probe.patch"
CC = os.environ.get("CC", "cc")


def compile_probe(src, output, **defines):
    subprocess.run([
        CC, "-O2", "-Wall", "-Wextra", "-Werror", "-DTEST_FRAMES=8",
        *(f"-D{k}={v}" for k, v in defines.items()),
        "-I" + str(HEADERS), str(src), str(HEADERS / "avc-headers.c"),
        str(HEADERS / "avc-v4l2.c"), "-o", str(output),
    ], check=True)


class TailProbe(unittest.TestCase):
    def test_plans_and_fixtures(self):
        self.assertEqual(hashlib.sha256(BASE.read_bytes()).hexdigest(),
                         "931a9809d8bd0934161424be9b662d6d0a915d47d45703f293a24407fc8d57e2")
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            src, exe, base_exe = d / "probe.c", d / "probe", d / "baseline"
            subprocess.run(["patch", "-s", "--batch", "--forward", "-o",
                            str(src), str(BASE), str(PATCH)], check=True)
            compile_probe(BASE, base_exe)
            # Same image, two distinct page mappings. Changing 1 to 4096
            # cannot measure a subpage read on a page-exact image.
            for w, h, stride, tail in (
                (800, 480, 3200, 0), (800, 480, 3200, 1),
                (800, 480, 3200, 4096), (800, 480, 3264, 0),
                (800, 480, 3264, 2049), (800, 496, 3264, 0),
                (800, 464, 3264, 0), (320, 240, 1280, 1),
            ):
                with self.subTest(w=w, h=h, stride=stride, tail=tail):
                    compile_probe(src, exe, TEST_WIDTH=w, TEST_HEIGHT=h,
                                  TEST_RGBA_STRIDE=stride, TEST_TAIL_BYTES=tail)
                    logical = stride * h
                    backing = (logical + tail + 4095) // 4096 * 4096
                    values = list(map(int, subprocess.check_output([str(exe), "--plan"]).split()))
                    self.assertEqual(values, [w, h, stride, logical, backing, backing-logical])
                    if (w, h, stride) == (800, 480, 3200):
                        for fmt in ("nv12", "rgba"):
                            a = subprocess.check_output([str(exe), "--fixture", fmt])
                            b = subprocess.check_output([str(base_exe), "--fixture", fmt])
                            self.assertEqual(hashlib.sha256(a).digest(), hashlib.sha256(b).digest())


if __name__ == "__main__":
    unittest.main()
