#!/usr/bin/env python3
"""Independent host AVC decoder/fixture check. No devices or network."""
import argparse
import json
import pathlib
import re
import statistics
import subprocess

W, H, N = 320, 240, 8
Y = W*H
FRAME = Y*3//2

def check(path, require_idr=False):
    if not path.is_file() or not 0 < path.stat().st_size <= 8*1024*1024:
        raise ValueError("missing or oversized bitstream")
    data = path.read_bytes()
    units = [u for u in re.split(rb"\x00\x00\x00?\x01", data) if u]
    if any(u[0] & 0x80 for u in units):
        raise ValueError("invalid NAL forbidden_zero_bit")
    types = [u[0]&31 for u in units]
    if not data.startswith((b"\x00\x00\x01", b"\x00\x00\x00\x01")):
        raise ValueError("not Annex B")
    if not all(t in types for t in (7, 8, 5)):
        raise ValueError("missing SPS/PPS/IDR")
    args = ["ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "frame=width,height,key_frame,pict_type",
            "-show_frames", "-of", "json", str(path)]
    frames = json.loads(subprocess.run(args, capture_output=True, check=True,
                                      timeout=20).stdout)["frames"]
    if len(frames) != N or any(f["width"] != W or f["height"] != H for f in frames):
        raise ValueError("wrong decoded frame count or dimensions")
    if require_idr and (not all(f["key_frame"] for f in frames) or 1 in types):
        raise ValueError("not an all-IDR stream")
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror",
                          "-err_detect", "explode", "-i", str(path), "-map", "0:v:0",
                          "-frames:v", str(N+1), "-pix_fmt", "yuv420p", "-f",
                          "rawvideo", "-"], capture_output=True, check=True, timeout=20).stdout
    if len(raw) != N*FRAME:
        raise ValueError("wrong decoded byte count")
    maes, chromas = [], []
    for f in range(N):
        decoded = raw[f*FRAME:(f+1)*FRAME]
        expected = bytes(16 + (219*(240 if f*24 <= x < f*24+24 and y < 80
                    else 24+(x//40)*24+(y//80)*8)+127)//255
                         for y in range(H) for x in range(W))
        mae = statistics.mean(abs(a-b) for a,b in zip(decoded[:Y], expected))
        chroma = statistics.mean(abs(a-128) for a in decoded[Y:])
        # Marker position independently catches stale, dropped or reordered frames.
        cols = [statistics.mean(decoded[y*W+x] for y in range(16,64)
                               for x in range(i*24+4,i*24+20)) for i in range(N)]
        if max(range(N), key=cols.__getitem__) != f or mae > 12 or chroma > 8:
            raise ValueError(f"frame {f}: marker/luma/chroma mismatch ({mae:.2f}, {chroma:.2f})")
        maes.append(round(mae, 3))
        chromas.append(round(chroma, 3))
    return {"frames": N, "width": W, "height": H, "bytes": len(data),
            "idr_nals": types.count(5), "key_frames": sum(f["key_frame"] for f in frames),
            "nal_types": sorted(set(types)), "luma_mae_by_frame": maes,
            "chroma_mae_by_frame": chromas, "status": "decoded_fixture_pass"}

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("bitstream", type=pathlib.Path)
    p.add_argument("--require-idr", action="store_true")
    args = p.parse_args()
    print(json.dumps(check(args.bitstream, args.require_idr), indent=2))
