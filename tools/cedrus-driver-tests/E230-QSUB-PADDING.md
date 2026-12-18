# E230 quarter-resolution reconstruction allocation floor (#864)

Static evidence from the same hash-pinned V851SE libsdvenc.so
as E230-PARA1-WIDTH.md; no vendor execution. The stock
h264InitMemRecRefE230 function begins at ELF VA 0x13e94c.

* 0x13e9ac..0x13e9e0: read 16-aligned output dimensions from
  context offsets 0x11d0 and 0x11cc, then derive
  qw = align(width/4,16) and vh = align(height/4+2,8).
* 0x13e9e4..0x13e9fc: compute qw*vh + 2048 and save at sp+24.
  0x13ea00..0x13ea18: compute
  (align(qw/16,32)*2 + ceil((qw/16)/48)*32)*(vh/8) + 2048,
  save at sp+28.
* 0x13eb54..0x13eb58 passes the first size to the allocator.
  The second allocation uses the sp+28 value later in the loop
  (0x13edb8..0x13edd0). Both allocation addresses are shifted
  right 8 when stored in the reference buffer tables.

The old driver used align(height/4+9,8) but omitted the explicit
2048-byte tails. Extra rows and page rounding sometimes suffice;
they do not guarantee the same minimum allocation size. In the
65,536 16-aligned width/height pairs from 16 through 4096 (the
advertised V2 geometry range, not proof of hardware support),
the previous page-rounded data region fell short in 3,840 pairs
and the info region in 30,592 pairs (32,568 unique pairs).
Largest deficits were 1,920 and 1,952 bytes respectively.

| Geometry | Old data / info (bytes) | Stock requested minimum | New data / info |
|---|---:|---:|---:|
| 320x240 | 8192 / 4096 | 7168 / 2816 | 8192 / 4096 |
| 800x480 | 28672 / 4096 | 28672 / 3584 | 28672 / 4096 |
| 1280x720 | 61440 / 4096 | 60928 / 4256 | 61440 / 8192 |
| 1920x1088 | 139264 / 4096 | 136448 / 5408 | 139264 / 8192 |

Use the maximum of the old and stock requested sizes before page
alignment. No shrink or speculative changes to other allocations.
The DMA budget estimator follows the new calculation. This is a
vendor allocation-floor correction, not evidence that the extra
padding is accessed by the hardware. It cannot explain the
observed 800x480 fault by itself because the old allocation
already met both vendor minima at that geometry. LBC and 3D
coefficient sizes are unchanged and not hardware-validated by this
work; the host test compiles their arithmetic and checks that the
auxiliary reservation ends after LBC (e230_aux_size). It also checks
reconstruction luma/chroma coverage and sum against `rec_size`, and
pins the 256-aligned `lbc_line` register expression as fitting its
shifted 32-bit field (semantic LBC extent remains unverified without
register readback).

Host tests:
    python3 tools/cedrus-driver-tests/test-qsub-padding.py
    python3 tools/cedrus-driver-tests/test-qsub-padding.py --vendor-elf /private/libsdvenc.so
    python3 tools/cedrus-budget/test-budget.py

No full kernel build or live validation. Keep #864 open.
