# V851SE Cedrus first-frame corruption (#835)

Existing CatPlay 7.2.13-c2a, jLap, 2026-12-08, /dev/video1 (cedrus-enc).
No new kernel boot or flash. 320x240 eight-frame fixture, default controls.
The original capture-first format negotiation failed before allocation.
Input-first negotiation accepted NV12 and AB24 and produced:

| | NV12 | RGBA |
|---|---:|---:|
| Raw buffer bytes | 115200 | 307200 |
| Capture buffer bytes | 1048576 | 1048576 |
| Setup ms | 14 | 22 |
| Frame latency ms | 1–2 | 1–2 |
| Wall ms | 55 | 66 |
| Max RSS KiB | 4924 | 5660 |
| IRQ increments | 8 | 8 |
| Output bytes | 1107 | 1052 |

CMA free 16104 -> 16100 -> 16096 KiB. Both original streams fail
libavcodec 62: zero decoded frames, first NAL 0x87/0x88 with forbidden
bit set and repeated 16-bit values, missing other parameter set. Both
contain one IDR and seven P slices. The exact synthetic captures (no
private media) are preserved as hex with verified hashes in fixtures/
and reconstruct-captured-headers.py.

## Isolation experiment

Replace only the malformed 31-byte prefix using software SPS/PPS derived
from the repository defaults. Original slice bytes unchanged. On jLap,
libavcodec 62 decoded eight 320x240 YUV420 frames in each stream without
errors, moving bar positions 0 through 7. Per-frame luma MAE:
NV12 0.095, 0.120, 0.149, 0.145, 0.157, 0.156, 0.184, 0.184;
RGBA 0.616, 0.643, 0.672, 0.691, 0.674, 0.732, 0.733, 0.712.
Chroma and non-grayscale channel order were not assessed. No VUI in the
replacement; timing and exact running kernel build remain unverified.

    python3 test-host.py
    python3 test-captured-headers.py
    python3 reconstruct-captured-headers.py nv12 > /tmp/nv12-reconstructed.h264
    python3 check-output.py /tmp/nv12-reconstructed.h264

Repeat for rgba. The last command needs ffmpeg/ffprobe and includes
chroma checks. Reconstructed output is deliberately not all-IDR.
This capture-only substitution is not a production repair.

## Source audit

0003-media-cedrus-add-v2-h264-encoder.patch generates SPS/PPS and slice
headers through the hardware PUT_BITS port. Valid slices isolate the
observed corruption to the parameter-set prefix, but do not distinguish
generation from subsequent overwrite/cache effects. The put-bits helper
ignores cedrus_poll() return values; SPS toggles emulation prevention
around its payload, PPS does not; alignment reads hardware stream length.
VUI timing code appears to reverse numerator/denominator of seconds
per frame. These are source findings, not proven explanations.

Confirm running kernel build against patch stack. Instrument SPS, PPS,
slice and completion boundaries: bit length, poll status, first bytes
only where DMA CPU ownership permits. Propagate timeout and output
overflow instead of reporting success. Compare hardware parameters with
a bounded software RBSP writer using actual controls. Consider emitting
software parameter sets with hardware slices only after validating
ownership, offsets, bounds and control semantics. Require independently
decoded unmodified output and explicit all-IDR controls before dashboard
integration. No kernel rebuild or device execution in this PR.
