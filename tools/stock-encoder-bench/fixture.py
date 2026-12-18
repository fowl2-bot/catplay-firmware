#!/usr/bin/env python3
"""Deterministic 320x240 NV12 eight-frame synthetic fixture for #819.

The byte layout matches fixture.h/fixture-dump.c and the #813 independence
checker: BT.601 limited-range grayscale grid with a moving bright bar, neutral
chroma. No devices, network or vendor code.
"""
import argparse
import hashlib
import json
import pathlib
import sys

W, H, FRAMES = 320, 240, 8
Y_BYTES = W * H
UV_BYTES = W * H // 2
FRAME_BYTES = Y_BYTES + UV_BYTES
TOTAL_BYTES = FRAMES * FRAME_BYTES
EXPECTED_SHA256 = "73e2ab569149bfd304a3744456994228ae4c5097e43d21cc07ab8bf1127662a4"


def luma(x, y, frame):
    if frame * 24 <= x < frame * 24 + 24 and y < 80:
        return 240
    return 24 + (x // 40) * 24 + (y // 80) * 8


def frame_bytes(frame):
    if not 0 <= frame < FRAMES:
        raise ValueError("frame outside fixture range")
    y = bytes(
        16 + (219 * luma(x, y, frame) + 127) // 255
        for y in range(H)
        for x in range(W)
    )
    return y + bytes([128]) * UV_BYTES


def fixture_bytes():
    data = b"".join(frame_bytes(f) for f in range(FRAMES))
    digest = hashlib.sha256(data).hexdigest()
    if digest != EXPECTED_SHA256:
        raise ValueError(f"fixture formula drifted: sha256={digest}")
    return data


def manifest(data=None):
    data = fixture_bytes() if data is None else data
    if len(data) != TOTAL_BYTES:
        raise ValueError(f"expected {TOTAL_BYTES} bytes, got {len(data)}")
    frames = [data[i * FRAME_BYTES:(i + 1) * FRAME_BYTES] for i in range(FRAMES)]
    return {
        "format": "nv12",
        "width": W,
        "height": H,
        "frames": FRAMES,
        "frame_bytes": FRAME_BYTES,
        "total_bytes": TOTAL_BYTES,
        "sha256": hashlib.sha256(data).hexdigest(),
        "frame_sha256": [hashlib.sha256(f).hexdigest() for f in frames],
        "contract": {
            "all_idr": True,
            "fps_num": 10,
            "fps_den": 1,
            "gop": 1,
            "qp": 26,
            "threads": 1,
            "zerolatency": True,
        },
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=pathlib.Path,
                        help="write deterministic raw NV12 fixture bytes")
    parser.add_argument("--manifest", type=pathlib.Path,
                        help="write JSON fixture manifest (hashes and contract)")
    parser.add_argument("--verify", type=pathlib.Path,
                        help="byte-compare an existing raw NV12 fixture")
    args = parser.parse_args(argv)
    if not (args.out or args.manifest or args.verify):
        parser.error("provide at least one of --out, --manifest or --verify")
    data = fixture_bytes()
    if args.out:
        args.out.write_bytes(data)
    if args.manifest:
        args.manifest.write_text(json.dumps(manifest(data), indent=2) + "\n")
    if args.verify:
        try:
            actual = args.verify.read_bytes()
        except OSError as exc:
            print(f"fixture verify failed: {exc}", file=sys.stderr)
            return 1
        if actual != data:
            print(f"fixture verify failed: {args.verify} is not the pinned "
                  f"deterministic fixture ({len(actual)} bytes, "
                  f"sha256={hashlib.sha256(actual).hexdigest()})",
                  file=sys.stderr)
            return 1
    print(json.dumps(manifest(data), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
