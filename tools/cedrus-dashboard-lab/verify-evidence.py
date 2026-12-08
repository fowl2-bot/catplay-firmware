#!/usr/bin/env python3
"""Offline audit of the hash-pinned 800x480 two-buffer V851SE run.

The raw stream failed correctness; do not silently repair missing slices.
Only intact IDR packets may be independently decoded for diagnosis.
"""
import argparse
import collections
import gzip
import hashlib
import pathlib
import re
import statistics
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent / "evidence"
RAW_HASH = "09dee52308757bb2571e10d9d309683c5398149b4c651f7efb15a3b83061ce76"
START = re.compile(rb"\x00\x00(?:\x00)?\x01")
ROW = re.compile(r"^frame=(\d+) latency_ms=(\d+) bytes=(\d+) flags=(0x[0-9a-f]+) capture_index=(\d+)$", re.M)
COLORS = [(82,90,240),(145,54,34),(41,240,110),(210,16,146),
          (170,166,16),(107,202,222),(235,128,128),(16,128,128)]

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def read_file(name):
    b = (ROOT / name).read_bytes()
    expected = (ROOT / (name+".sha256")).read_text().split()[0]
    require(hashlib.sha256(b).hexdigest() == expected, f"{name} hash")
    return b

def inspect():
    read_file("stress.c")
    metrics = read_file("two-nv12.metrics").decode()
    failure = read_file("two-rgba.metrics").decode()
    data = gzip.decompress((ROOT / "two-nv12.h264.gz").read_bytes())
    require(len(data) == 127539 and hashlib.sha256(data).hexdigest() == RAW_HASH, "raw hash/size")
    headers = bytes.fromhex(re.search(r"^headers=([0-9a-f]+)$", metrics, re.M)[1])
    require(headers.hex() == "00000001674d401f96540641e908000003000800000301e4200000000168ce3112", "unexpected negotiated headers")
    rows = ROW.findall(metrics)
    require(len(rows) == 90, "missing packet metrics")
    pos, good = 0, []
    damage = collections.Counter()
    for i, (frame, latency, size, flags, index) in enumerate(rows):
        n, idx = int(size), int(index)
        require(int(frame) == i and idx == i % 2 and int(flags,16) == 0x4009, "unexpected frame/index/flags")
        require(60 < n <= len(data)-pos, "packet size")
        pkt = data[pos:pos+n]
        pos += n
        starts = [(m.start(),pkt[m.end()]) for m in START.finditer(pkt) if m.end() < n]
        if idx == 0:
            require(not starts, "unexpected intact NAL in corrupt packet")
            end = 0
            while end+2 <= n and pkt[end:end+2] == pkt[:2]:
                end += 2
            require(end == 60, "unexpected damage extent")
            damage[end] += 1
        else:
            require(starts == [(0,0x67),(25,0x68),(33,0x45)], "unexpected intact packet layout")
            good.append((i, headers+pkt[33:]))
    require(pos == len(data) and len(good) == 45 and damage == {60:45}, "capture accounting")
    require("Page fault for 0x00377000 (master 0, dir rd)" in failure and
            "frame processing timed out!" in failure and
            "frames=0 encoded_bytes=0" in failure, "RGBA failure evidence")
    latency = sorted(int(r[1]) for r in rows)
    print(f"NV12: 90 returned, 45 intact IDRs, 45 missing NALs; "
          f"capture index 0 damaged 60 bytes each; raw correctness FAIL")
    print(f"Latency ms min/median/p95/max={latency[0]}/{statistics.median(latency)}/{latency[85]}/{latency[-1]}")
    print("RGBA: IOMMU read fault and timeout before first frame; no ranking")
    return good

def decode(good):
    # The input consists only of independently decodable IDR packets.
    # Decode with known negotiated software headers, never fabricate missing ones.
    stream = b"".join(x[1] for x in good)
    r = subprocess.run(["ffmpeg","-nostdin","-v","error","-xerror","-err_detect","explode",
                        "-f","h264","-i","pipe:0","-map","0:v:0","-frames:v","46",
                        "-pix_fmt","yuv420p","-f","rawvideo","pipe:1"],
                       input=stream,capture_output=True,check=True,timeout=30)
    require(not r.stderr,"decoder errors")
    w,h=800,480
    y,c=w*h,w*h//4
    size=y+2*c
    require(len(r.stdout)==len(good)*size,"decoded frame size/count")
    worst=[0.,0.,0.]
    for f,(original,_) in enumerate(good):
        b=r.stdout[f*size:(f+1)*size]
        planes=[b[:y],b[y:y+c],b[y+c:]]
        for col in range(8):
            expected=COLORS[(col+original)%8]
            means=[]
            for j,p in enumerate(planes):
                step=1 if j==0 else 2
                stride=w//step
                x=(col*100+25)//step
                span=(100//step)//2
                rows=[p[row*stride+x:row*stride+x+span] for row in range(80//step,400//step)]
                means.append(sum(map(sum,rows))/(len(rows)*span))
                worst[j]=max(worst[j],abs(means[-1]-expected[j]))
            near=min(range(8),key=lambda k:sum((means[j]-COLORS[k][j])**2 for j in range(3)))
            require(near==(col+original)%8,"wrong color/order")
    require(max(worst)<=3,"excess color error")
    print(f"Independent intact-IDR decode: {len(good)}/45; max patch mean YUV errors {worst}. Raw stream still FAIL.")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--decode",action="store_true")
    a=p.parse_args()
    good=inspect()
    if a.decode:
        decode(good)
