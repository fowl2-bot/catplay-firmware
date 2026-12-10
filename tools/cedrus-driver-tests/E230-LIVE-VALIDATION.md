# E230/V851SE encoder: reproducible live-validation record

2026-12-10, V851SE 64 MiB DDR2 bench, native Linux jLap USB operator.
This is an evidence record for eventual Linux media upstream work, not
an upstream-ready patch series or a CatPlay system qualification.

## Revision and scope

Linux 7.2.13, recipe SRCREV 3c172eede0d6b889ead876f45cc843070209208f,
local GCC 15.2 diagnostic build, not production BitBake/Clang/LTO.
Baseline patch stack b49611f36654dca774921ce84b76f95f1ea4d232;
.config SHA256 363a1fbdd4b2c3d0e018214141ab1cce37e71e41b7189d023da9363fcb9a49cf
(ARM DMA-IOMMU, dynamic debug, 16 MiB CMA).
The historical L3b initramfs and storage/watchdog-disabled DTB were
unchanged across these candidates. All boots were FEL/RAM-only, no NAND
write; the bench was restored to installed Stage-N1 after each session.

* PR571: diagnostic distinction between PUT_BITS_READY and cache-sync.
  Live candidate #3 timed out in cache-sync, not put-bits.
* PR592 (merge 69b926b5d96cc613c6a19aa3011e6c85527e9ef1):
  E230 completion uses put-bits wait instead of VE_TOP_RESET cache
  synchronization; legacy V2 poll retained. Dedicated MB-RC DMA
  allocation ALIGN(512 + height_mbs * 12, 4096) and programming
  AVC+0xbc, rather than writing statistics into capture IOVA 0.
* Candidate #4: baseline + PR571 + PR592's two fixes. FIT SHA256
  5253ead4a0669fcafbb012d52f2103e57882bbd52f2718d1e90ac1722739fbae.
* Candidate #5: #4 plus merged PR477 PARAM_1 width and PR484 qsub
  padding corrections (see companion notes). FIT SHA256
  8d44ff516fbf84517377ead9b200acb7a771afc48ef440e683afafe036be1886.
  Image SHA256 ec0ad0befbff88ed6d718fc8b46953acd614d713e5d85f664d1ac5e636c73660.
  This is a controlled patch subset, not a claim that every later target
  branch commit was live-tested.

## Evidence and independent reproduction

Stock libsdvenc.so SHA256
a99a503831a6216c62aa92f19cccc0380aaafdb84390c6c2c3cbf176df8eb594
from stock SWU identified in E230-PARA1-WIDTH.md.
CheckRegValue_h264+0x38 polls AVC+0x1c bit 9. h264InitMemory allocates
12 * height_mbs + 500 bytes for MB-RC; ELF VA 0x13c3c0 writes phys >> 8
to AVC+0xbc. The observed prefix overwrite was 2 * height_mbs bytes
(30 at 320x240, 60 at 800x480), always when capture index zero used IOVA
zero. ARM's legacy DMA-IOMMU allocator permits zero; it is not itself
a DMA mapping error. These static observations plus controlled live
before/after runs support the fixes, not a complete register specification.
Do not redistribute or execute vendor binaries for upstream review.

The directory evidence/2026-12-10 contains byte-exact synthetic 8-frame
captures, original traces/metrics, 90-frame metrics and decoder reports.
SHA256SUMS covers every retained file. The 90-frame bitstreams and full
boot artifacts remain on jLap under ~/cedrus-835-compile/; the reports
retain their hashes. No phone/user content. Run:

    cd tools/cedrus-driver-tests/evidence/2026-12-10
    sha256sum -c SHA256SUMS
    ffmpeg -v error -err_detect explode -i 320x240/capture.h264 -f null -
    ffmpeg -v error -err_detect explode -i 800x480/cap_nv12_8f.h264 -f null -
    ffmpeg -v error -err_detect explode -i 720p/cap_720p_nv12_8f.h264 -f null -

Exact live decode reports used libavcodec 62.11.100, strict error
detection and moving BT.601 colour patches; no header repair. Reproduce
host source regressions from repository root with python3 -B:
test-header-port.py, test-e230-trace.py, test-para1-width.py,
test-qsub-padding.py (all under tools/cedrus-driver-tests/), and
tools/cedrus-budget/test-budget.py. The synthetic fixture generator
is in tools/cedrus-dashboard-lab/evidence/stress.c; the exact size-specific
benchmark source is archived as evidence/2026-12-10/bench.c. Live wrapper/decoder verification scripts are still host artifacts;
they must be archived before claiming full one-command reproduction.

## Measured results

Two raw and two 1 MiB coded buffers, all-IDR synthetic frames.
Memory figures in KiB are sampled MemAvailable drops, not CMA use
or a direct measurement of physically resident process memory.

| Candidate and workload | Decoded | Hardware latency ms | Wall ms | Effective fps | Requested DMA KiB | Peak drop KiB |
|---|---:|---:|---:|---:|---:|---:|
| #4 320x240 NV12 8f | 8/8 | 1-2 | 267 | 29.96 | not audited | 2944 |
| #5 800x480 NV12 8f | 8/8 | 3-4 | 374 | 21.39 | 6084 | 6132 |
| #5 800x480 NV12 90f | 90/90 | 2-3 | 3011 | 29.89 | 6084 | 6216 |
| #5 800x480 RGBA 8f | 1/8 | 3 (f0) | 2186 | n/a | 7956 | 7992 |
| #5 1280x720 NV12 8f | 8/8 | 6-7 | 346 | 23.12 | 11628 | 11656 |
| #5 1280x720 NV12 90f | 90/90 | 6-7 | 3625 | 24.83 | 11628 | 11896 |

CmaFree 16112 KiB throughout. NV12 no IOMMU faults; all decoded colour
patches matched within one chroma code value. 720p90f used 2993.7 ms
user CPU time generating synthetic input: hardware latency suggests
headroom but does not prove sustained 720p30. Pre-generate or reuse
fixtures in the next throughput test. Allocation reclamation was near
complete; remaining small drops reflect RAM-backed capture files.
No simultaneous codecs, real dashboard, production services, or
head-unit acceptance tested. Do not infer 1080p or HEVC support.

## Remaining RGBA fault: precise boundary, not yet a fix

800x480 RGBA stride 3200, sizeimage 1536000 (0x177000), exactly page
aligned. Job 0 raw IOVA 0x200000 ends at 0x377000; the adjacent MB-RC
mapping at 0x377000 masks a read beyond the raw surface. Job 1 raw
IOVA 0x600000 ends at 0x777000; master 0 faults on read at 0x777000
and frame times out. Both header writes completed. NV12 recovery
passed 188 subsequent frames on the same boot. Trace "c" is the
generic computed chroma address, not proof it was programmed:
cedrus_enc.c zeros chroma_addr for RGBA before the actual MMIO writes.

Do not simply allocate unrelated memory at the fault address or
increase stride without knowing what hardware expects. A controlled
next experiment can negotiate larger backing allocations while
keeping logical width/height/stride unchanged, then compare exact
input tail access against known canaries and pixel decode, with
unmapped guard after the allocation. Test multiple page-exact and
non-page-exact geometries and imported buffers (MMAP, DMA-BUF and
USERPTR where supported). A valid upstream solution needs a justified
sizeimage/alignment contract for all buffer import paths and must not
allow reads from another allocation. Check vendor ISP input registers,
stride/height rounding and allocator tail padding first. If safe RGBA
bounds cannot be established, disable that format until corrected;
NV12 remains usable for the dashboard.

## Upstream checklist

Keep separate, bisectable commits for E230 header sync, MB-RC allocation,
width calculation, qsub allocation and any RGBA bounds correction; split
diagnostics/tests from functional changes. Port against actual current
Linux media tree and discuss V4L2 encoder API/format negotiation with
maintainers. Include exact DT compatible and non-E230 regression scope,
allocation failure/unwind tests, actual test harness source, raw valid
and failing fixtures, and independent decode results. Vendor
disassembly is supporting evidence, not a license to copy vendor code.
No upstream submission or acceptance has occurred.

Public same-chip context: https://bbs.aw-ol.com/topic/5484 (Tina 5,
NV21 hardware H264, reported application throughput; exact SDK source
not retrieved). Bootlin earlier encoder:
https://bootlin.com/blog/open-source-linux-kernel-support-for-the-allwinner-v3-v3s-s3-h-264-video-encoder/.
Neither is proof of this NV12/RGBA implementation or head-unit output.
