#!/usr/bin/env python3
"""Offline tests only: compile in temporary directory and exercise fixture/CLI."""
import pathlib
import subprocess
import tempfile
import unittest

SOURCE = pathlib.Path(__file__).with_name("smoke.c")

class SmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.bin = pathlib.Path(cls.tmp.name) / "smoke"
        subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra",
                        "-Werror", "-pedantic", str(SOURCE), "-o", str(cls.bin)],
                       check=True, timeout=30)

    def run_smoke(self, *args):
        return subprocess.run([str(self.bin), *args], capture_output=True, timeout=5)

    def test_fixture(self):
        rgba = self.run_smoke("--fixture", "rgba")
        nv12 = self.run_smoke("--fixture", "nv12")
        self.assertEqual(rgba.returncode, 0, rgba.stderr)
        self.assertEqual(nv12.returncode, 0, nv12.stderr)
        self.assertEqual(len(rgba.stdout), 8*320*240*4)
        self.assertEqual(len(nv12.stdout), 8*320*240*3//2)
        for f in range(8):
            rgb = rgba.stdout[f*307200:(f+1)*307200]
            yuv = nv12.stdout[f*115200:(f+1)*115200]
            self.assertEqual(rgb[3::4], b"\xff"*76800)
            self.assertEqual(rgb[0::4], rgb[1::4])
            self.assertEqual(rgb[0::4], rgb[2::4])
            expected = bytes(16+(219*x+127)//255 for x in rgb[0::4])
            self.assertEqual(yuv[:76800], expected)
            self.assertEqual(yuv[76800:], b"\x80"*38400)
            self.assertEqual(rgb[4*(f*24)], 240)
            if f:
                self.assertNotEqual(rgb[0], 240)

    def test_cli_rejects_non_video_paths(self):
        for args in [(), ("--fixture", "rgb"), ("/dev/null", "nv12"),
                     ("/dev/video", "rgba"), ("/dev/video1/../null", "nv12")]:
            r = self.run_smoke(*args)
            self.assertEqual(r.returncode, 2)
            self.assertEqual(r.stdout, b"")

    def test_broken_pipe(self):
        p = subprocess.Popen([str(self.bin), "--fixture", "rgba"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p.stdout.close()
        _, stderr = p.communicate(timeout=5)
        self.assertEqual(p.returncode, 1, stderr)

if __name__ == "__main__":
    unittest.main()
