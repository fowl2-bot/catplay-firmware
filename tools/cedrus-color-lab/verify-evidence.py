#!/usr/bin/env python3
"""Offline verification of the exact synthetic 2026-12-08 V851SE captures.

No device access. Default validates provenance, packet boundaries, all-IDR
structure, capture-index-specific corruption, and byte equality across input
memory modes. --decode additionally requires ffmpeg on PATH. Substitution
is ONLY for these hash-pinned lab captures, not general-purpose stream repair.
"""
import argparse
import hashlib
import pathlib
import re
import statistics
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent / "evidence"
HEADERS = bytes.fromhex("00000001674d401f96540a0f9080000003008000000a420000000168ce3112")
COLORS = [(82,90,240),(145,54,34),(41,240,110),(210,16,146),
          (170,166,16),(107,202,222),(235,128,128),(16,128,128)]
HASHES = {
    "nv12": "749e018bdb4dafa0a7599d8558273ff55c32f5be8fb13197d0fad70b9dcf7fe9",
    "rgba": "b0e295a6fd2a64147a34399ea27081758642020e86e966337cf9a1b3bdd9bd4b",
    "userptr": "b0e295a6fd2a64147a34399ea27081758642020e86e966337cf9a1b3bdd9bd4b",
    "dmabuf": "b0e295a6fd2a64147a34399ea27081758642020e86e966337cf9a1b3bdd9bd4b",
}
# V4L2 memory enums. The legacy NV12/RGBA captures predate input_memory
# logging, so the field is optional for them but must match if present.
MEMORY = {
    "nv12": (1, False),
    "rgba": (1, False),
    "userptr": (2, True),
    "dmabuf": (4, True),
}
ROW = re.compile(r"^frame=(\d+) latency_ms=(\d+) bytes=(\d+) flags=(0x[0-9a-f]+)(?: capture_index=(\d+))?$",
                 re.M)
START = re.compile(rb"\x00\x00(?:\x00)?\x01")

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def read_verified(name, pinned=None):
    data = (ROOT / name).read_bytes()
    fields = (ROOT / (name + ".sha256")).read_text().split()
    require(len(fields) == 2 and fields[1] == name, f"{name} sidecar target")
    digest = hashlib.sha256(data).hexdigest()
    require(digest == fields[0], f"{name} sidecar hash")
    if pinned is not None:
        require(digest == pinned, f"{name} pinned capture hash")
    return data

def parse_metrics(name, metrics):
    """Validate mode provenance and frame rows for one pinned evidence set."""
    expected_memory, require_provenance = MEMORY[name]
    memory_fields = re.findall(r"^input_memory=(\d+)$", metrics, re.M)
    require(len(memory_fields) <= 1, f"{name}: duplicate input_memory fields")
    if require_provenance:
        require(len(memory_fields) == 1, f"{name}: missing input_memory field")
    if memory_fields:
        require(int(memory_fields[0]) == expected_memory,
                f"{name}: input_memory {memory_fields[0]} != {expected_memory}")
    require(re.search(r"^headers=([0-9a-f]+)$", metrics, re.M)[1] == HEADERS.hex(),
            "software header readback")
    raw_rows = ROW.findall(metrics)
    require(len(raw_rows) == 8, "packet count")
    rows = []
    for i, (frame, latency, size, flags, idx) in enumerate(raw_rows):
        require(int(frame) == i and int(flags, 16) & 8, "frame order/keyframe flag")
        capture_index = int(idx) if idx else None
        if require_provenance:
            require(capture_index is not None, f"{name}: frame {i} missing capture_index")
        if capture_index is not None:
            require(capture_index == i % 4, f"{name}: unexpected capture rotation")
        rows.append((frame, latency, size, flags, capture_index))
    return rows

def read_capture(name):
    raw = read_verified(f"{name}.h264", HASHES[name])
    metrics = read_verified(f"{name}.metrics").decode()
    rows = parse_metrics(name, metrics)
    _, require_provenance = MEMORY[name]
    pos = 0
    rebuilt = bytearray()
    bad = []
    for i, (frame, latency, size, flags, idx) in enumerate(rows):
        require(int(size) > 35 and pos+int(size) <= len(raw), "packet size")
        pkt = raw[pos:pos+int(size)]
        pos += len(pkt)
        nals = [(m.start(), pkt[m.end()]) for m in START.finditer(pkt)
                if m.end() < len(pkt)]
        if nals == [(31, 0x45)]:
            bad.append(i)
            if require_provenance:
                require(idx is not None and idx == 0,
                        f"{name}: corruption outside capture index zero")
            else:
                require(idx is None or idx == 0,
                        "corruption outside capture index zero")
        else:
            require(nals == [(0, 0x67), (23, 0x68), (31, 0x45)], "unexpected NAL layout")
        rebuilt.extend(HEADERS)
        rebuilt.extend(pkt[31:])
    require(pos == len(raw) and bad == [0, 4], "capture size/corruption mismatch")
    return bytes(rebuilt), bad

def decode_color(data):
    result = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror",
                             "-err_detect", "explode", "-f", "h264", "-i", "pipe:0",
                             "-map", "0:v:0", "-frames:v", "9", "-pix_fmt", "yuv420p",
                             "-f", "rawvideo", "pipe:1"], input=data,
                            capture_output=True, timeout=20, check=True)
    require(not result.stderr, "decoder errors")
    W, H = 320, 240
    Y, C = W*H, W*H//4
    require(len(result.stdout) == 8*(Y+2*C), "decoded size")
    maxerr = [0., 0., 0.]
    for frame in range(8):
        b = result.stdout[frame*(Y+2*C):(frame+1)*(Y+2*C)]
        planes = [b[:Y], b[Y:Y+C], b[Y+C:]]
        for col in range(8):
            actual = []
            for i, plane in enumerate(planes):
                step = 1 if i == 0 else 2
                w = W//step
                actual.append(statistics.mean(plane[y*w+x]
                    for y in range(40//step,200//step)
                    for x in range((40*col+8)//step,(40*col+32)//step)))
            expected = COLORS[(col+frame)%8]
            nearest = min(range(8), key=lambda k: sum(
                (actual[i]-COLORS[k][i])**2 for i in range(3)))
            require(nearest == (col+frame)%8, "color/order mismatch")
            for i in range(3):
                maxerr[i] = max(maxerr[i], abs(actual[i]-expected[i]))
    require(max(maxerr) <= 3, "unexpected color error")
    return maxerr

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--decode", action="store_true", help="run FFmpeg independent pixel check")
    args = p.parse_args()
    for name in ("color.c", "color-sharing.c"):
        read_verified(name)
    streams = {}
    for name in HASHES:
        streams[name], bad = read_capture(name)
        print(f"{name}: 8 IDR slices; malformed prefixes {bad}; hash verified")
        if args.decode:
            print(f"  decoded 8/8; 64/64 patches; max YUV mean error {decode_color(streams[name])}")
    require(streams["rgba"] == streams["userptr"] == streams["dmabuf"], "input-mode mismatch")
    print("RGBA bitstreams identical across all input memory modes.")

if __name__ == "__main__":
    main()
