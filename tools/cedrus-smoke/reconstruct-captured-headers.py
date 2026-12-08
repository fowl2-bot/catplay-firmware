#!/usr/bin/env python3
"""Offline reproduction for two exact synthetic captures; NOT a production repair."""
import hashlib
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
CAPTURES = {
    "nv12": "da33eea67c1c1ba45f62b82fbbe1f7e21873d58674e5324c4074f4a71d37d6d6",
    "rgba": "aba1e9e34036fcaf9fd794e54f59b9f6f51f60879f619e1f0ba32a04baead593",
}
# 320x240 main CAVLC, level 3.1, frame_num/POC widths 8, one reference,
# initial QP 26, chroma offset +4. No VUI: timing is not preserved.
HEADERS = bytes.fromhex("00000001674d401f96540a0f880000000168ce3112")

def capture(name):
    if name not in CAPTURES:
        raise ValueError("unknown capture")
    return bytes.fromhex((HERE / "fixtures" / f"v851se-20261208-{name}.hex").read_text())

def reconstructed(name, data):
    if name not in CAPTURES or hashlib.sha256(data).hexdigest() != CAPTURES[name]:
        raise ValueError("not an exact known synthetic capture")
    if data[:4] != b"\x00\x00\x00\x01" or data[31:36] != b"\x00\x00\x00\x01\x45":
        raise ValueError("unexpected captured layout")
    return HEADERS + data[31:]

if __name__ == "__main__":
    import argparse
    import sys
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("capture", choices=CAPTURES)
    args = p.parse_args()
    sys.stdout.buffer.write(reconstructed(args.capture, capture(args.capture)))
