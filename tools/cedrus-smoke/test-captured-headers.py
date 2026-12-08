#!/usr/bin/env python3
"""Regression: preserved captures, invalid-header rejection, exact slice preservation."""
import importlib.util
import pathlib
import re
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

diag = load("diag", "reconstruct-captured-headers.py")
checker = load("checker", "check-output.py")

class HeaderRegression(unittest.TestCase):
    def test_original_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "original.h264"
            for name in diag.CAPTURES:
                p.write_bytes(diag.capture(name))
                with self.assertRaisesRegex(ValueError, "forbidden_zero_bit"):
                    checker.check(p)

    def test_only_parameter_sets_replaced(self):
        for name in diag.CAPTURES:
            b = diag.capture(name)
            repaired = diag.reconstructed(name, b)
            self.assertEqual(repaired[len(diag.HEADERS):], b[31:])
            nal = [u[0] for u in re.split(rb"\x00\x00\x00?\x01", repaired) if u]
            self.assertEqual([u & 31 for u in nal], [7, 8, 5]+[1]*7)
            self.assertTrue(all(not (u & 0x80) for u in nal))

    def test_rejects_modified_or_unknown_capture(self):
        b = diag.capture("nv12")
        for name, data in [("rgba", b), ("unknown", b), ("nv12", b[:-1]+bytes([b[-1]^1]))]:
            with self.assertRaises(ValueError):
                diag.reconstructed(name, data)

if __name__ == "__main__":
    unittest.main()
