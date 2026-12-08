#!/usr/bin/env python3
"""Host-only tests, independent RBSP reader and mock V4L2 readback."""
import ctypes as C
import pathlib
import subprocess
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent

class Params(C.Structure):
    _fields_ = [(k, C.c_uint32) for k in (
        "width", "height", "frame_num_bits", "poc_bits", "refs",
        "profile_idc", "level_idc", "entropy_cabac", "transform8x8",
        "initial_qp")] + [("chroma_qp_offset", C.c_int32),
                          ("tick_num", C.c_uint32), ("tick_den", C.c_uint32)]

def params(**kw):
    p = Params(320, 240, 8, 8, 1, 77, 31, 0, 0, 26, 4, 0, 0)
    for k, v in kw.items():
        setattr(p, k, v)
    return p

def rbsp(data):
    out = bytearray()
    zeros = 0
    for i, x in enumerate(data):
        if zeros >= 2 and x == 3:
            assert i+1 < len(data) and data[i+1] <= 3
            zeros = 0
            continue
        assert not (zeros >= 2 and x <= 2)
        out.append(x)
        zeros = zeros+1 if x == 0 else 0
    return out

class Reader:
    def __init__(self, data):
        self.bits = "".join(f"{x:08b}" for x in rbsp(data))
        self.i = 0
    def u(self, n):
        end = self.i+n
        assert end <= len(self.bits)
        x = int(self.bits[self.i:end], 2)
        self.i = end
        return x
    def ue(self):
        n = 0
        while self.u(1) == 0:
            n += 1
        return (1 << n)-1 + (self.u(n) if n else 0)
    def se(self):
        n = self.ue()
        return (n+1)//2 if n % 2 else -(n//2)
    def end(self):
        assert self.u(1) == 1
        assert self.bits[self.i:] == "0"*(len(self.bits)-self.i)
        assert len(self.bits)-self.i < 8

class HeaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        d = pathlib.Path(cls.tmp.name)
        flags = ["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-pedantic"]
        so = d/"headers.so"
        subprocess.run(flags+["-shared", "-fPIC", str(HERE/"avc-headers.c"), "-o", str(so)], check=True)
        cls.lib = C.CDLL(str(so))
        cls.lib.avc_write_headers.argtypes = [C.POINTER(Params), C.POINTER(C.c_uint8), C.c_size_t]
        cls.lib.avc_write_headers.restype = C.c_int
        exe = d/"mock"
        subprocess.run(flags+["-Dioctl=mock_ioctl", str(HERE/"avc-headers.c"),
                              str(HERE/"avc-v4l2.c"), str(HERE/"test-v4l2.c"), "-o", str(exe)], check=True)
        cls.mock = exe

    def encode(self, p, cap=128):
        out = (C.c_uint8*128)(*([0xa5]*128))
        n = self.lib.avc_write_headers(C.byref(p), out, cap)
        if n < 0:
            self.assertEqual(bytes(out), b"\xa5"*128)
            return None
        self.assertEqual(bytes(out[n:]), b"\xa5"*(128-n))
        self.assertLessEqual(n, cap)
        return bytes(out[:n])

    def test_exact_known_capture_header(self):
        self.assertEqual(self.encode(params()).hex(), "00000001674d401f96540a0f880000000168ce3112")

    def test_independent_round_trip(self):
        for p in (params(), params(width=1280, height=720, tick_num=1001, tick_den=30000,
                                  initial_qp=40, chroma_qp_offset=7),
                  params(width=16, height=16, frame_num_bits=4, poc_bits=16,
                         initial_qp=0, chroma_qp_offset=0, tick_num=1, tick_den=1)):
            b = self.encode(p)
            self.assertIsNotNone(b)
            units = b.split(b"\0\0\0\1")
            self.assertEqual([u[0] for u in units[1:]], [0x67, 0x68])
            s = Reader(units[1][1:])
            self.assertEqual([s.u(8) for _ in range(3)], [77, 64, 31])
            self.assertEqual([s.ue() for _ in range(5)],
                             [0, p.frame_num_bits-4, 0, p.poc_bits-4, 1])
            self.assertEqual(s.u(1), 0)
            self.assertEqual([s.ue(), s.ue()], [p.width//16-1, p.height//16-1])
            self.assertEqual([s.u(1) for _ in range(4)], [1, 0, 0, bool(p.tick_num)])
            if p.tick_num:
                self.assertEqual(s.u(4), 0)
                self.assertEqual(s.u(1), 1)
                self.assertEqual([s.u(32), s.u(32)], [p.tick_num, 2*p.tick_den])
                self.assertEqual([s.u(1), s.u(4)], [1, 0])
            s.end()
            q = Reader(units[2][1:])
            self.assertEqual([q.ue(), q.ue(), q.u(1), q.u(1)], [0]*4)
            self.assertEqual([q.ue(), q.ue(), q.ue(), q.u(1), q.u(2)], [0]*5)
            self.assertEqual([q.se(), q.se(), q.se()],
                             [p.initial_qp-26, p.initial_qp-26, p.chroma_qp_offset])
            self.assertEqual([q.u(1), q.u(1), q.u(1)], [1, 0, 0])
            q.end()

    def test_bounds_and_no_partial_output(self):
        b = self.encode(params())
        self.assertEqual(self.encode(params(), len(b)), b)
        for n in range(len(b)):
            self.assertIsNone(self.encode(params(), n))
        for kw in ({"width": 0}, {"height": 241}, {"width": 4096},
                   {"width": 1920, "height": 1088}, {"profile_idc": 100},
                   {"level_idc": 40}, {"refs": 2}, {"entropy_cabac": 1},
                   {"transform8x8": 1}, {"frame_num_bits": 3}, {"poc_bits": 17},
                   {"initial_qp": 52}, {"chroma_qp_offset": -1},
                   {"chroma_qp_offset": 8}, {"tick_num": 1}, {"tick_den": 1},
                   {"tick_num": 1, "tick_den": 2**31},
                   {"width": 1280, "height": 720, "tick_num": 1, "tick_den": 31}):
            with self.subTest(kw=kw):
                self.assertIsNone(self.encode(params(**kw)))

    def test_emulation_prevention(self):
        # A very small nonzero timing rational produces long runs of zero bytes.
        b = self.encode(params(tick_num=1, tick_den=1))
        self.assertIn(b"\0\0\3", b)
        self.assertEqual(len(b.split(b"\0\0\0\1")), 3)

    def test_v4l2_snapshot(self):
        subprocess.run([str(self.mock)], check=True, timeout=5)

if __name__ == "__main__":
    unittest.main()
