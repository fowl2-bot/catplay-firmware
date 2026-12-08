#!/usr/bin/env python3
"""Check the actual patched PARA1 selection against the vendor width formula.

No kernel build or vendor execution. Optional --vendor-elf checks the pinned
stock library's file-backed ARM instruction words before running host tests.
"""
import argparse
import hashlib
from pathlib import Path
import re
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PATCH = next((ROOT / "meta-sunxi").rglob("0003-media-cedrus-add-v2-h264-encoder.patch"))
SHA256 = "a99a503831a6216c62aa92f19cccc0380aaafdb84390c6c2c3cbf176df8eb594"
WORDS = {
    0x140780: 0xe2805a01,  # context + 0x1000
    0x140794: 0xe2806d46, 0x14079c: 0xe2866008,
    0x1407b4: 0xe1a00006, 0x1407bc: 0xebfb59db,
    0x140890: 0xe2800c0b, 0x140894: 0xe58400b4,
    0x140adc: 0xe5953194, 0x140ae8: 0xe283000f,
    0x140afc: 0xe1a00220, 0x140b10: 0xe58501e8,
    0x13fed0: 0xe59341e8, 0x13fedc: 0xe2844003,
    0x13feec: 0xe1a04124, 0x13fef4: 0xe284402f,
    0x13ff64: 0xe59fc2f8, 0x13ff6c: 0xe0854c94,
    0x13ff74: 0xe1a0c2a5, 0x13ff7c: 0xe7c5211c,
    0x13ff88: 0xe5c32281, 0x140264: 0xaaaaaaab,
    0x142cc8: 0xe59470b4, 0x142dcc: 0xe5953280,
    0x142dd8: 0xe5873008,
}


def verify_elf(path, words=WORDS):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("unexpected stock ELF SHA256")
    if data[:7] != b"\x7fELF\x01\x01\x01" or struct.unpack_from("<H", data, 18)[0] != 40:
        raise ValueError("expected ELF32 little-endian ARM")
    phoff = struct.unpack_from("<I", data, 28)[0]
    entsize, count = struct.unpack_from("<HH", data, 42)
    if entsize != 32 or phoff + entsize * count > len(data):
        raise ValueError("invalid ELF program header table")
    for address, expected in words.items():
        matches = []
        for i in range(count):
            typ, offset, vaddr, _, filesz, _, _, _ = struct.unpack_from(
                "<8I", data, phoff + i * entsize)
            if typ == 1 and vaddr <= address and address + 4 <= vaddr + filesz:
                pos = offset + address - vaddr
                if pos + 4 <= len(data):
                    matches.append(struct.unpack_from("<I", data, pos)[0])
        if matches != [expected]:
            raise ValueError(f"instruction mismatch at {address:#x}")
    print(f"Verified {len(words)} pinned stock ARM words", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendor-elf", type=Path)
    args = parser.parse_args()
    if args.vendor_elf:
        verify_elf(args.vendor_elf)
    text = "\n".join(line[1:] for line in PATCH.read_text().splitlines()
                     if line.startswith("+") and not line.startswith("+++"))
    match = re.search(r"(\tif \(cedrus_enc_h264_is_e230\(dev\)\)\n"
                      r"\t\tstride_mbs_div_48 = .*?;\n"
                      r"\telse\n\t\tstride_mbs_div_48 = .*?;)", text)
    if not match:
        raise ValueError("cannot find the actual driver selection")
    source = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdbool.h>
#define DIV_ROUND_UP(n,d) (((n)+(d)-1)/(d))
struct ctx { unsigned width_mbs; };
struct pix { unsigned bytesperline; };
static bool cedrus_enc_h264_is_e230(bool dev) { return dev; }
static unsigned actual(bool dev, unsigned width, unsigned stride) {
    struct ctx ctx = { DIV_ROUND_UP(width,16) }, *h264_ctx = &ctx;
    struct pix pix = { stride }, *pix_format = &pix;
    unsigned stride_mbs_div_48;
""" + match[1] + r"""
    return stride_mbs_div_48;
}
int main(void) {
    unsigned n = 0;
    for (unsigned w=1; w<=4096; ++w) {
        unsigned mb = (w+15)/16, t = ((mb+3)>>2)+47;
        unsigned vendor = (unsigned)(((uint64_t)t * UINT64_C(0xaaaaaaab))>>37);
        if (vendor != (w+3071)/3072) return 1;
        for (unsigned bpp=1; bpp<=4; bpp+=3) {
            for (unsigned pad=0; pad<=128; pad+=64) {
                unsigned stride = ((w*bpp+63)&~63u)+pad;
                if (actual(true,w,stride) != vendor ||
                    actual(false,w,stride) != (stride/16+47)/48) {
                    fprintf(stderr,"width=%u stride=%u vendor=%u\n",w,stride,vendor);
                    return 1;
                }
                ++n;
            }
        }
    }
    printf("%u width/stride cases matched stock initializer and preserved legacy behavior\n",n);
    return 0;
}
"""
    with tempfile.TemporaryDirectory(prefix="cedrus-para1-") as d:
        p = Path(d)
        (p/"test.c").write_text(source)
        subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                        str(p/"test.c"), "-o", str(p/"test")], check=True)
        subprocess.run([str(p/"test")], check=True)


if __name__ == "__main__":
    main()
