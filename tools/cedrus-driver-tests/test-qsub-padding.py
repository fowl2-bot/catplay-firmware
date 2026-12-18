#!/usr/bin/env python3
"""Compile the actual E230 qsub allocation arithmetic; compare stock minima."""
import argparse
from pathlib import Path
import re
import runpy
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PATCH = next((ROOT / "meta-sunxi").rglob("0003-media-cedrus-add-v2-h264-encoder.patch"))
WORDS = {
    0x13e9ac: 0xe597b1d0, 0x13e9b0: 0xe597a1cc,
    0x13e9b4: 0xe1a0312b, 0x13e9bc: 0xe2838002,
    0x13e9c0: 0xe1a0012a, 0x13e9c4: 0xe2181007,
    0x13e9c8: 0xe200200f, 0x13e9cc: 0x1283800a,
    0x13e9d0: 0x10488001, 0x13e9d4: 0xe3520000,
    0x13e9d8: 0x12800010, 0x13e9dc: 0xe3a01030,
    0x13e9e0: 0x10400002, 0x13e9e4: 0xe0030098,
    0x13e9e8: 0xe1a00240, 0x13e9ec: 0xe280901f,
    0x13e9f0: 0xe2833b02, 0x13e9f4: 0xe3c9901f,
    0x13e9f8: 0xe280002f, 0x13e9fc: 0xe58d3018,
    0x13ea00: 0xebfb69ff, 0x13ea04: 0xe1a09089,
    0x13ea08: 0xe0890280, 0x13ea0c: 0xe1a081c8,
    0x13ea10: 0xe0000098, 0x13ea14: 0xe2803b02,
    0x13ea18: 0xe58d301c, 0x13eb54: 0xe59d1018,
    0x13eb58: 0xebfb6829,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendor-elf", type=Path)
    args = parser.parse_args()
    if args.vendor_elf:
        verify = runpy.run_path(str(Path(__file__).with_name("test-para1-width.py")))["verify_elf"]
        verify(args.vendor_elf, WORDS)
    text = "\n".join(line[1:] for line in PATCH.read_text().splitlines()
                     if line.startswith("+") and not line.startswith("+++"))
    match = re.search(r"(\tqsub_w = ALIGN\(pix_format->width >> 2, 16\);.*?"
                      r"\tlbc_offset = qsub_info_offset \+ ALIGN\(qsub_info_size, SZ_4K\);\n"
                      r"\th264_buffer->e230_aux_size = lbc_offset \+ lbc_size;)", text, re.S)
    if not match:
        raise ValueError("actual qsub region allocation arithmetic missing")
    rec = re.search(r"(\th264_buffer->rec_luma_size = ALIGN\(width_mbs, 2\) \* 16 \*.*?"
                    r"\th264_buffer->rec_size = ALIGN\(h264_buffer->rec_luma_size \+\n\s+h264_buffer->rec_chroma_size, SZ_4K\);)",
                    text, re.S)
    if not rec:
        raise ValueError("actual reconstruction allocation arithmetic missing")
    coef = re.search(r"(\th264_buffer->e230_3d_coef_size = ALIGN\(20 \* height_mbs \*\n\s+ALIGN\(width_mbs, 8\), SZ_4K\);)", text, re.S)
    if not coef:
        raise ValueError("actual 3D coef allocation arithmetic missing")
    lbc_line = re.search(r"u32 lbc_line = ALIGN\(\(width \* 96 \* 683\) >> 10, 256\);", text)
    if not lbc_line:
        raise ValueError("actual E230 LBC line register arithmetic missing")
    source = r"""
#include <stdio.h>
#define SZ_2K 2048u
#define SZ_4K 4096u
#define DIV_ROUND_UP(n,d) (((n)+(d)-1)/(d))
#define ALIGN(n,d) (DIV_ROUND_UP(n,d)*(d))
#define max(a,b) ((a)>(b)?(a):(b))
struct pix { unsigned width,height; };
struct buf { unsigned rec_luma_size,rec_chroma_size,rec_size,e230_3d_coef_size,e230_aux_size; };
static int check(unsigned w,unsigned h,unsigned *short_data,unsigned *short_info,unsigned *short_any) {
    struct pix p = {w,h}, *pix_format = &p;
    struct buf b = {0}, *h264_buffer = &b;
    unsigned width_mbs = DIV_ROUND_UP(w,16), height_mbs = DIV_ROUND_UP(h,16);
    unsigned qsub_w,qsub_h,stock_qsub_h,qsub_info_row_size;
    unsigned qsub_data_size,qsub_info_size,qsub_info_offset,lbc_offset,lbc_size;
""" + match[1] + "\n" + rec[1] + "\n" + coef[1] + r"""
    /* Independent translation of the stock ARM sequence.
     * Input dimensions are already 16-aligned. */
    unsigned qw = ((w/4+15)/16)*16;
    unsigned vh = ((h/4+2+7)/8)*8;
    unsigned col = qw/16;
    unsigned row = ((col+31)/32)*64 + ((col+47)/48)*32;
    unsigned vd = qw*vh + 2048;
    unsigned vi = row*(vh/8) + 2048;
    unsigned oh = ((h/4+9+7)/8)*8;
    unsigned od = ((qw*oh+4095)/4096)*4096;
    unsigned oi = ((row*(oh/8)+4095)/4096)*4096;
    unsigned nd = ((vd+4095)/4096)*4096;
    unsigned ni = ((vi+4095)/4096)*4096;
    unsigned rec = ((((width_mbs+1)/2)*2)*16 * ((((height_mbs+1)+3)/4)*4 + ((((height_mbs+1)/2)+3)/4)*4) * 16 + 4095) / 4096 * 4096;
    unsigned coef_expect = ((20*height_mbs*(((width_mbs+7)/8)*8) + 4095)/4096)*4096;
    *short_data += od<vd;
    *short_info += oi<vi;
    *short_any += od<vd || oi<vi;
    if (qsub_info_offset != max(od,nd) ||
        lbc_offset-qsub_info_offset != max(oi,ni) ||
        lbc_size != ALIGN(w*h*2,SZ_4K) ||
        qsub_info_offset % SZ_4K || lbc_offset % SZ_4K ||
        h264_buffer->rec_size != rec ||
        h264_buffer->e230_3d_coef_size != coef_expect ||
        h264_buffer->rec_size % SZ_4K || h264_buffer->e230_3d_coef_size % SZ_4K) {
        fprintf(stderr,"allocation mismatch %ux%u\n",w,h);
        return 1;
    }
    /* Aux layout: qsub data, qsub info and LBC are packed in order and the
     * reserved allocation ends after LBC (e230_aux_size). */
    if (qsub_data_size > qsub_info_offset ||
        qsub_info_offset + qsub_info_size > lbc_offset ||
        lbc_offset + lbc_size > h264_buffer->e230_aux_size ||
        h264_buffer->e230_aux_size != max(od,nd) + max(oi,ni) + ALIGN(w*h*2,SZ_4K)) {
        fprintf(stderr,"aux layout mismatch %ux%u\n",w,h);
        return 1;
    }
    /* Reconstruction luma/chroma planes must cover the coded macroblock
     * geometry and fit inside the page-rounded rec allocation. */
    if (h264_buffer->rec_luma_size < w*h ||
        h264_buffer->rec_chroma_size < w*h/2 ||
        h264_buffer->rec_luma_size + h264_buffer->rec_chroma_size >
            h264_buffer->rec_size ||
        h264_buffer->rec_luma_size < ALIGN(w,16) * (ALIGN(h,16) + 16)) {
        fprintf(stderr,"reconstruction coverage mismatch %ux%u\n",w,h);
        return 1;
    }
    return 0;
}
int main(void) {
    unsigned n=0,sd=0,si=0,sa=0;
    /* Issue #864 / #889: 800x480 must meet stock minima (no shortfall). */
    {
        unsigned w=800,h=480; unsigned d=0,i=0,a=0;
        if (check(w,h,&d,&i,&a) || d || i || a) return 2;
    }
    for (unsigned w=16;w<=4096;w+=16)
        for (unsigned h=16;h<=4096;h+=16) {
            if (check(w,h,&sd,&si,&sa)) return 1;
            ++n;
        }
    if (n!=65536 || sd!=3840 || si!=30592 || sa!=32568) return 1;
    printf("%u geometry cases passed; previous shortfalls data=%u info=%u either=%u; 800x480 meets stock minima; rec coverage/coef/lbc/aux allocation end checked\n",n,sd,si,sa);
    return 0;
}
"""
    for w in range(16, 4097, 16):
        line = (((w * 96 * 683) >> 10) + 255) // 256 * 256
        if not line or line % 256 or (line << 2) > 0xffffffff:
            raise AssertionError(f"LBC line register arithmetic out of range at width {w}")
    with tempfile.TemporaryDirectory(prefix="cedrus-qsub-") as d:
        p = Path(d)
        (p/"test.c").write_text(source)
        subprocess.run(["cc","-std=c11","-O2","-Wall","-Wextra","-Werror",
                        str(p/"test.c"),"-o",str(p/"test")],check=True)
        subprocess.run([str(p/"test")],check=True)


if __name__ == "__main__":
    main()
