# Cedrus color and memory-interface evidence — 2026-12-08 (#852)

On the existing jLap-attached V851SE, Linux 7.2.13-c2a (exact kernel
build not independently established), /dev/video1 cedrus-enc.
Tests ran entirely in RAM using a temporary USB-NCM host address,
removed afterward. No reboot, flash, or persistent device change.
All four runs used 320x240, 8 frames of moving saturated color columns,
Main/CAVLC, level 3.1, QP26, chroma offset +4, 1/10 s, GOP closure 1,
GOP size 1, prepend SPS/PPS 1. Controls read back on the same encoder fd.
The software writer from #417 produced the 31-byte prefix recorded in
all metrics files.

| Input | Setup ms | Latency ms | Wall ms | RSS KiB | Bytes |
|---|---:|---:|---:|---:|---:|
| NV12 MMAP |17|1–2|51|4928|3383|
| RGBA MMAP |18|1–2|55|5664|3430|
| RGBA USERPTR |15|2–4|64|5680|3430|
| RGBA DMA-BUF |18|2–3|61|6864|3430|

Both queues advertised MMAP, USERPTR, DMABUF; EXPBUF succeeded on both.
USERPTR actually queued page-aligned allocated input memory. DMABUF
actually imported the exported raw buffers from a distinct nonstreaming
V4L2 context, with CPU writes enclosed by DMA_BUF_IOCTL_SYNC START/END.
All three RGBA bitstreams have identical SHA256. This is not evidence
of renderer/GPU interoperability or the absence of driver-internal copies.
Each run added 8 Cedrus interrupts; total 16 -> 48. CMA returned near
baseline after each run. No sustained test yet.

## Correctness and corruption

Every packet is an IDR slice beginning at offset 31. Frames 0 and 4
have corrupt first 31 bytes; other packets have recognisable SPS/PPS.
USERPTR and DMABUF metrics explicitly identify index 0 as corrupt,
with capture buffers rotating 0,1,2,3. Corruption is independent of
input memory type. Buffer-specific overwrite/coherency is a stronger
hypothesis than universally broken parameter generation, not yet proven.
Even the recognisable hardware SPSs have different VUI timing bytes
from the software-generated SPS. Do not treat raw output as validated.

Replacing each exact captured prefix offline with the generated
parameter sets, leaving all slices unchanged, yielded 8/8 decoded
320x240 YUV420 frames using installed libavcodec 62 on jLap. All
64/64 moving color patches matched; maximum center-patch mean errors
Y/U/V were 0/1/1 (NV12) and 1/2/2 (RGBA). No decode errors. USERPTR and
DMA-BUF were byte-identical to RGBA MMAP.

## Reproduce offline

    python3 verify-evidence.py
    python3 verify-evidence.py --decode   # requires ffmpeg
    python3 test-verify-evidence.py       # host-only fail-closed checks

The exact experimental C sources and metrics are archival evidence,
not production or an instruction to run on a live dongle. They were
compiled on jLap with arm-linux-gnueabihf-gcc -static -s -O2 -std=c11
-Wall -Wextra -Werror -pedantic, linking the merged tools/cedrus-headers
avc-headers.c and avc-v4l2.c. Binary hashes: color
4d23b56802437a76cbc39130a3d698a6b7ac94731c0730583665198076faa35f;
color-sharing
d3de50fe05047b9c99281cbb6e2adc3b4a408d281e6590e6e2074bc2ab357161.
The archived cleanup paths were exercised only on successful runs;
review teardown on errors before any further device execution.
All four small raw synthetic captures are stored as actual .h264 files,
with their independently recorded raw SHA-256 sidecars. Run
`(cd evidence && sha256sum -c *.sha256)` to verify every archived file.
The verifier additionally checks each capture against its original pinned
digest before packet parsing. For USERPTR and DMA-BUF evidence it requires
the recorded `input_memory` value to match the expected V4L2 memory type and
requires `capture_index` on every frame row, including index zero on the
corrupt packets; legacy NV12/RGBA metrics may omit `input_memory` but are
rejected if a present value disagrees. `test-verify-evidence.py` exercises
those fail-closed paths without a device or decoder.

## Outstanding

- Production Rust backend: explicitly matched controls, bounded per-packet
  validation and software header generation; fail closed on unsupported
  layouts; fallback to x264. Don't assume fixed 31-byte offsets for other
  configurations.
- Root-cause isolation: vary output buffer count/order and allocation,
  compare capture MMAP vs DMABUF with correct sync; instrument driver
  ownership at header boundaries. Do not touch DMA memory while device-owned.
- Sustained realistic dashboard resolution, repeated start/stop, transitions,
  thermal/CMA/recovery and x264 comparison.
- Actual concurrent hardware decode requires a separate stateless V4L2
  request-API decoder harness and controlled scheduling. Not tested.
- Real renderer-export interop not tested. No flashing or kernel build.
