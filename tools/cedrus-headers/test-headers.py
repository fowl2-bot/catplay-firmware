#!/usr/bin/env python3
"""Host-only tests, independent RBSP reader and mock V4L2 readback."""
import ctypes as C
import hashlib
import pathlib
import subprocess
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SMOKE = HERE.parent / "cedrus-smoke"
# SHA-256 of the preserved 320x240 synthetic E230 captures (#835).
CAPTURES = {
    "nv12": "da33eea67c1c1ba45f62b82fbbe1f7e21873d58674e5324c4074f4a71d37d6d6",
    "rgba": "aba1e9e34036fcaf9fd794e54f59b9f6f51f60879f619e1f0ba32a04baead593",
}
# Reconstruction from the no-VUI control set, and the exact hardware SPS/PPS
# captured from the E230 at 30 fps. Kept literal so the writer is checked
# against captures, not against another copy of itself.
CAPTURE_HEADERS = bytes.fromhex("00000001674d401f96540a0f880000000168ce3112")
HW_HEADERS = bytes.fromhex(
    "00000001674d401f96540a0f9080000003008000001e420000000168ce3112")
BUFFER = 4096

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
        cls.lib.avc_rebuild_stream.argtypes = [C.POINTER(Params), C.POINTER(C.c_uint8),
                                              C.c_size_t, C.POINTER(C.c_uint8), C.c_size_t]
        cls.lib.avc_rebuild_stream.restype = C.c_int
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

    def capture(self, name):
        data = bytes.fromhex(
            (SMOKE/"fixtures"/f"v851se-20261208-{name}.hex").read_text())
        self.assertEqual(hashlib.sha256(data).hexdigest(), CAPTURES[name])
        return data

    def rebuild(self, p, data, cap=BUFFER):
        out = (C.c_uint8*BUFFER)(*([0xa5]*BUFFER))
        src = (C.c_uint8*max(len(data), 1)).from_buffer_copy(data or b"\0")
        n = self.lib.avc_rebuild_stream(C.byref(p), src, len(data), out, cap)
        if n < 0:
            self.assertEqual(bytes(out), b"\xa5"*BUFFER)
            return None
        self.assertLessEqual(n, cap)
        self.assertEqual(bytes(out[n:]), b"\xa5"*(BUFFER-n))
        return bytes(out[:n])

    def test_exact_known_capture_header(self):
        self.assertEqual(self.encode(params()).hex(),
                         CAPTURE_HEADERS.hex())

    def test_exact_hardware_capture_header(self):
        # Exact E230 SPS/PPS captured at 320x240, QP 26, chroma +4, 30 fps
        # (#835). The synthetic reconstruction above drops VUI; this proves
        # the writer also reproduces the hardware timing bits.
        self.assertEqual(self.encode(params(tick_num=1, tick_den=30)),
                         HW_HEADERS)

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
        for tick in ((1, 1), (1, 30), (0xffffffff, 0x7fffffff), (0x10000, 1)):
            b = self.encode(params(tick_num=tick[0], tick_den=tick[1]))
            self.assertIsNotNone(b)
            units = [u for u in b.split(b"\0\0\0\1") if u]
            self.assertEqual([u[0] for u in units], [0x67, 0x68])
            for unit in units:
                payload = unit[1:]
                zeros = 0
                for i, x in enumerate(payload):
                    if zeros >= 2 and x <= 3:
                        # Every raw 00 00 0x must be escaped as 00 00 03 0x.
                        self.assertEqual(x, 3)
                        self.assertLessEqual(payload[i+1], 3)
                        zeros = 0
                    else:
                        zeros = zeros+1 if x == 0 else 0
                self.assertLess(zeros, 2)
        # A very small nonzero timing rational produces long runs of zero bytes.
        self.assertIn(b"\0\0\3", self.encode(params(tick_num=1, tick_den=1)))

    def test_captured_fixture_reconstruction(self):
        for name in CAPTURES:
            data = self.capture(name)
            # Captured layout: one corrupt parameter set (forbidden bit set:
            # SPS for NV12, PPS for RGBA) and then one IDR plus seven P
            # slices; the hardware wrote no second parameter set.
            self.assertEqual(data[:4], b"\0\0\0\1")
            self.assertEqual(data[4] & 31, 7 if name == "nv12" else 8)
            self.assertTrue(data[4] & 0x80)
            self.assertEqual(data[31:36], b"\0\0\0\1\x45")
            out = self.rebuild(params(), data)
            self.assertEqual(out, CAPTURE_HEADERS + data[31:])
            self.assertTrue(all(not (u[0] & 0x80)
                                for u in out.split(b"\0\0\0\1") if u))
            self.assertEqual([u[0] & 31 for u in out.split(b"\0\0\0\1") if u],
                             [7, 8, 5]+[1]*7)
            # The 30 fps variant is the exact hardware parameter sets.
            self.assertEqual(self.rebuild(params(tick_num=1, tick_den=30), data),
                             HW_HEADERS + data[31:])

    def test_rebuild_rejects_unexpected_structure(self):
        data = self.capture("nv12")
        sps, slices = data[:31], data[31:]
        pps = b"\0\0\0\1\x68\xce\x31\x12"
        for stream in (sps+slices, sps+pps+slices, pps+sps+slices):
            self.assertIsNotNone(self.rebuild(params(), stream))
        bad = {
            "empty": b"",
            "no slices": sps,
            "no start code": b"garbage",
            "truncated start code": slices+b"\0\0\0\1",
            "pps only": pps,
            "duplicate sps": sps+sps+slices,
            "duplicate pps": pps+pps+slices,
            "sps after slice": sps+slices+sps,
            "sei": sps+b"\0\0\0\1\x06\x05"+slices,
            "aud": sps+b"\0\0\0\1\x09\x10"+slices,
            "filler": slices+b"\0\0\0\1\x0c\0",
            "forbidden slice": sps+b"\0\0\0\1\xc5"+slices[4:],
        }
        for name, stream in bad.items():
            with self.subTest(name=name):
                self.assertIsNone(self.rebuild(params(), stream))

    def test_rebuild_bounds_and_start_codes(self):
        data = self.capture("nv12")
        out = self.rebuild(params(), data)
        self.assertEqual(self.rebuild(params(), data, len(out)), out)
        self.assertIsNone(self.rebuild(params(), data, len(out)-1))
        self.assertIsNone(self.rebuild(params(), data, 0))
        src = (C.c_uint8*len(data)).from_buffer_copy(data)
        sink = (C.c_uint8*BUFFER)()
        self.assertEqual(self.lib.avc_rebuild_stream(
            None, src, len(data), sink, BUFFER), -1)
        self.assertEqual(self.lib.avc_rebuild_stream(
            C.byref(params()), None, len(data), sink, BUFFER), -1)
        self.assertEqual(self.lib.avc_rebuild_stream(
            C.byref(params()), src, len(data), None, BUFFER), -1)
        # Three-byte start codes are accepted; slice-side bytes stay exact.
        short = data.replace(b"\0\0\0\1", b"\0\0\1")
        self.assertEqual(len(short), len(data)-9)
        self.assertEqual(self.rebuild(params(), short),
                         CAPTURE_HEADERS + short[30:])

    def test_control_variants(self):
        for qp in range(52):
            for chroma in range(8):
                b = self.encode(params(initial_qp=qp, chroma_qp_offset=chroma))
                self.assertIsNotNone(b)
                q = Reader(b.split(b"\0\0\0\1")[2][1:])
                self.assertEqual([q.ue(), q.ue(), q.u(1), q.u(1)], [0]*4)
                self.assertEqual([q.ue(), q.ue(), q.ue(), q.u(1), q.u(2)], [0]*5)
                self.assertEqual([q.se(), q.se(), q.se()],
                                 [qp-26, qp-26, chroma])
                self.assertEqual([q.u(1), q.u(1), q.u(1)], [1, 0, 0])
                q.end()
        for fn in (4, 5, 8, 12, 16):
            for poc in (4, 5, 8, 12, 16):
                b = self.encode(params(frame_num_bits=fn, poc_bits=poc))
                s = Reader(b.split(b"\0\0\0\1")[1][1:])
                self.assertEqual([s.u(8) for _ in range(3)], [77, 64, 31])
                self.assertEqual([s.ue() for _ in range(5)],
                                 [0, fn-4, 0, poc-4, 1])
                self.assertEqual(s.u(1), 0)
                self.assertEqual([s.ue(), s.ue()], [19, 14])
                self.assertEqual([s.u(1) for _ in range(4)], [1, 0, 0, 0])
                s.end()

    def test_v4l2_snapshot(self):
        subprocess.run([str(self.mock)], check=True, timeout=5)

if __name__ == "__main__":
    unittest.main()
