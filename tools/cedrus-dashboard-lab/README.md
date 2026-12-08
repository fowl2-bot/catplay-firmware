# 800x480 dashboard probe: failure evidence (#864/#835/#852)

## Live experiment

2026-12-09 Melbourne, existing 7.2.13-c2a V851SE kernel (exact build
unconfirmed), jLap serial/USB-NCM, /dev/video1. No flashing or boot
changes. Verified idle device and exclusive Orch leases. The archived
stress.c is the exact experimental source, linked against the merged
tools/cedrus-headers library. Compiler: arm-linux-gnueabihf-gcc
-DTEST_BUFS=2 -static -s -O2 -std=c11 -Wall -Wextra -Werror -pedantic.
Binary SHA256 e2d09937457d8190d1a49f74abbda82d6527793ea82b6ab1ea3076482bb96dd3.
Main/CAVLC level 3.1, QP26, chroma +4, 1/30 s, all-IDR controls
verified on the same fd, moving saturated color columns. Two raw
and two coded buffers requested and returned. Frame pacing targets
90 submissions in 3 seconds, not maximum throughput.

| Metric | NV12 | RGBA |
|---|---:|---:|
| Negotiated raw stride (bytes) |800|3200|
| Raw sizeimage (bytes) |576000|1536000|
| Coded sizeimage (bytes) |1048576|1048576|
| Returned packets |90|0|
| Latency min/median/p95/max (ms) |3/4/4/4|timeout|
| Wall time (ms) |3003|2063|
| Peak RSS (KiB) |3592|5460|
| MemAvailable before/after allocation (KiB) |38068/32008|37912/29976|
| MemAvailable after close (KiB) |37976|37996|

NV12 user CPU 1009459 us, sys 22432 us includes fixture generation,
pacing, writes and setup (not pure encode cost). 90 hardware IRQs.
CmaFree 16104->16100 after allocation, 15964 at end, recovered 16104
before RGBA. MemAvailable dropped ~6 MiB (NV12) / 7.75 MiB (RGBA)
while reported free CMA barely changed. Do not equate CMA deltas
with total DMA allocations; IOMMU-mapped system pages are plausible.
The samples are not a peak DMA residency measurement.

## Correctness failure

Exact compressed synthetic capture and SHA preserved in evidence/.
The NV12 stream fails: each of 45 packets from capture index 0 has
no Annex B NAL start at all and exactly 60 bytes of the same repeated
16-bit word at its beginning. The other 45 packets (index 1) contain
SPS, PPS, IDR at offsets 0,25,33. The kernel reports keyframe flags
on all 90; flags and successful DQBUF are insufficient. The corruption
extends into the slice header, so replacing SPS/PPS is NOT a sufficient
workaround at this resolution. At 320x240 the corrupted prefix was
approximately 28–30 bytes; at 800x480 it is 60. This corresponds
approximately to two bytes per macroblock row, a useful clue for
writeback overlap or stale data, not proof of its source.

The 45 intact IDRs decoded independently on jLap libavcodec 62
with negotiated software parameter sets and no errors. All moving
color columns matched expected positions and maximum center-patch
mean Y/U/V errors were 0/1/1. No production ranking.

RGBA first-frame IOMMU read fault 0x00377000 master 0, driver timeout,
error buffer and no IRQ increment. No further live operations:
stopped before repeat run or 1+1. Queues freed, process exited,
CmaFree restored, target scratch removed, host network restored and
leases released. Normal cleanup succeeded but codec recovery and
concurrent decoder operation remain untested.

## Source audit / next investigation

The currently merged 0003-media-cedrus-add-v2-h264-encoder.patch
has distinct ISP and AVC stride calculations. The ISP correctly
uses bytesperline / 64 for RGBA and /16 for NV12, then sets
CSI_STRIDE_1 to the macroblock stride for RGBA, twice for NV12.
The AVC PARA1 STRIDE_MBS_DIV_48 instead uses
DIV_ROUND_UP(bytesperline / 16, 48) irrespective of format. For
800-pixel width that is 5 for RGBA, 2 for NV12; for 320 pixels
it is 2 versus 1. This is a concrete unit inconsistency worth
checking against CedarX register programming, but the AVC field's
true semantics and the exact installed kernel revision are not
yet established. Do not blindly change the register value.
Check ISP input geometry, RGB address alignment/high bits, and the
read range against the fault IOVA. Compare E230 register units with
CedarX, especially stream/MB-info/motion-vector writeback addresses
and any indirect ports. The repeated-word length and buffer-index
dependence motivate checking overlapping mappings and register aliases.
Current kernel source already contains newer header-port fixes that
are not running on this dongle.

First preserve the running build identity and source/vendor evidence.
Then implement bounded diagnostics and an offline register/address
range regression. No production backend or concurrent load testing
until raw streams pass independently decoded correctness and the
RGBA IOMMU fault is resolved. No new live test without readiness and
lease; no flash/reboot assumed. This PR archives data, not a fix.

## Offline reproduction

    python3 verify-evidence.py
    python3 verify-evidence.py --decode  # optional installed ffmpeg

Default verification requires no decoder and checks exact source,
metrics and capture hashes, all packet boundaries, damage extent,
and the recorded RGBA fault. The optional path decodes only the 45
intact IDRs using the negotiated software headers. It does not
pretend that the missing frames were recovered.
