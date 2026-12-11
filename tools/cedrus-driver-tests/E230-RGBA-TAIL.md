# E230 packed RGB backing allocation (#889)

## Controlled live result, 2026-12-11

Candidate #5 (PR592 + PR477 + PR484) failed on the second 800x480
RGBA input at exactly IOVA + 1536000. The first slot had an
adjacent MB-RC mapping. Candidate #6 changed **only** the reported
sizeimage for 800x480 E230 RGBA with stride 3200: add 4096 bytes.
Unchanged geometry, pixel format, bytesperline, register programming,
other format paths and historical init/DT. This diagnostic patch is
archived byte-for-byte, not applied to the production kernel.

* Candidate #6 Image SHA256:
  0a1a12ab6f19531da18010ae27b527bf82abef7e2b097d5e19410adb3e7da2a1
* FIT SHA256:
  46f8bbf5d98982505a5b8471de165d9f68237a124853fa89fcabab4d95ed21aa
* Source patch and raw captures/reports: evidence/2026-12-11/
  (SHA256SUMS). Original benchmark source in evidence/2026-12-10/.
* FEL write/readback to RAM only, exact build #6 confirmed
  with zero_nand=1. op-10788-13xa1a final assertion erroneously
  retained the #4 build timestamp; no retry. Subsequent probes
  independently verified the actual #6 kernel, RAM root, empty MTD
  and benchmark hash.

| Probe | Decoded | Latency | Peak MemAvailable drop |
|---|---:|---:|---:|
| NV12 8 frames | 8/8 | see report | see report |
| RGBA 8 frames | 8/8 | 3-4 ms | 7992 KiB |
| RGBA 90 frames | 90/90 | 3-4 ms | 8100 KiB |

All 106 frames decode strictly (libavcodec 62.11.100) with moving
BT.601 colour-patch checks and corrupted-header negative control.
RGBA 90f 720/720 patches matched, maximum Y/U/V average error
[1,2,2], 45 frames per capture slot, 90 VE IRQs, zero IOMMU IRQs.
3624 ms elapsed (24.83 fps), dominated by 3310 ms CPU fixture
generation, not a real 30fps pipeline measurement. CMA free 16112
KiB throughout; MemAvailable 48852 -> 40752 -> 48728 KiB, residual
drop includes RAM-backed capture file. Original installed Stage-N1
restored via bounded S3 (op-10795-z0j3y4), all leases released.

**Inference limit:** one extra mapped page suffices for this workload.
It is not proof that the engine reads 4096 bytes, or that all other
resolutions/import paths are safe. A successful trial could still
mask a read into another allocation. Inspect actual mapped address
intervals; no deliberate IOVA guard gap was enforced.

## Vendor allocator audit

Exact stock V851SE libsdvenc.so (hash and extraction in
E230-PARA1-WIDTH.md). Static ARM disassembly only, no vendor execution.
The selected allocation path does NOT demonstrate an extra-page
input padding contract:

* VencAllocateInputBuf at 0x11c580..0x11c58c forwards the allocation
  parameter pointer to VencFbmAllocateBuffer without adjusting sizes.
* VencFbmAllocateBuffer 0x179230..0x17925c reads the two
  requested plane sizes at parameter offsets 0 and 4, stores
  them at FBM offsets 0xb30 and 0xb34 and passes the first size
  unchanged to the memory allocator. 0x179184..0x17919c similarly
  allocates the second plane when nonzero.
* ion_alloc_palloc_base 0x1134f4..0x113538 stores the incoming byte
  count into the ION request, sets alignment to 4096 and calls
  ioctl. 0x11360c..0x11361c maps the requested length.
  This establishes a userspace request, not what the vendor
  kernel actually maps or whether all memops take this branch.
* The public CedarX headers document caller-provided nSizeY/nSizeC;
  the stock caller for RGBA and any higher-level allocation
  padding still require tracing. Do not infer a universal
  size formula from a YUV example.

References:
https://github.com/Allwinner-Homlet/H6-CedarC/blob/master/include/vencoder.h
https://docs.allwinnertech.com/docs/soc/v861-tina-linux/en/venc/allwinner-developer-guide-linux-encoder-zh/
https://docs.kernel.org/6.4/userspace-api/media/v4l/pixfmt-v4l2.html

## Existing Linux mechanisms: do not invent a new allocator

Pinned Linux 7.2.13 patch stack:
* cedrus_proc.c registers v4l2_m2m_ioctl_create_bufs.
* v4l_create_bufs (v4l2-ioctl.c) sanitizes the passed format and
  dispatches it; v4l2_m2m_create_bufs -> vb2_create_bufs reads the
  requested single-planar sizeimage. No S_FMT renegotiation.
* cedrus_context_queue_setup accepts a requested plane size at
  least the negotiated sizeimage. vb2-core.c page-aligns the
  MMAP allocation. cedrus_context_buffer_prepare rejects
  undersized vb2 planes; vb2-dma-contig checks imported DMA-BUF
  length. These are the appropriate mechanisms for enforcing a
  *proven* larger sizeimage, including imported buffers.
* The logical frame/stride and the mapped backing length are distinct.
  Adding one byte to a page-exact request changes the mapping by a
  page, just like adding 4096. Merely comparing these requests cannot
  determine a subpage prefetch length. Use natural slack from
  different legal strides/geometries instead.
* The ARM32 legacy DMA-IOMMU allocator does not reserve a guard
  page. DMA API debugging can catch software mapping misuse,
  not an engine's valid-page overread. Do not treat its enablement
  as an overrun detector.

## Next experiment: same baseline FIT, different backing sizes

Use **candidate #5**, without the temporary #6 kernel change.
The patch rgba-tail-probe.patch applies to the exact archived
bench.c without altering it. For RGBA only, it requests an explicit
page-rounded backing size via CREATE_BUFS, verifies both allocated
slots and QUERYBUF lengths, initializes the whole backing, submits
the original logical payload and requires the unmodified driver
sizeimage. NV12 still uses REQBUFS. Fixed compile-time geometry and
tail (0..4096), two buffers, bounded 8-frame runs. No auto-discovery
or hardware use in --plan or --fixture mode.

Plan:

| Probe | Geometry | Stride | Requested extra | Mapped slack |
|---|---|---:|---:|---:|
| exact | 800x480 | 3200 | 0 | 0 |
| page | 800x480 | 3200 | 1 | 4096 |
| slack | 800x480 | 3264 | 0 | 2048 |
| slack | 800x496 | 3264 | 0 | 3072 |
| slack | 800x464 | 3264 | 0 | 1024 |
| exact | 320x240 | 1280 | 0 | 0 |
| page | 320x240 | 1280 | 1 | 4096 |

Start with 800x480 extra-page positive control and exact-length
negative control. Record mapped intervals, IOMMU IRQ deltas,
strict independent decode, canaries where feasible and recovery.
Do not continue after an unexpected error; verify codec reset and
NV12 recovery. Only compare tail lengths when the following IOVA is
actually unmapped; otherwise mark the result inconclusive. To
narrow the actual hardware bound, run matched stride/geometry
pairs and compare natural slack, not just the logical size request.
A guard IOVA gap may eventually be useful to remove adjacency
ambiguity, but is not implemented here. No new device boot
authorized or performed for these probes yet.

Host-only test:
    python3 -B tools/cedrus-driver-tests/test-rgba-tail-probe.py

The test compiles eight variants, checks the plan and compares
the unchanged default-geometry raw fixtures byte-for-byte with
the archived generator. It does not exercise the real ioctl or DMA.

Cross-build on jLap (ARM GCC, static, 8-frame variants):
    B=tools/cedrus-driver-tests
    patch --batch --forward -o /tmp/tail-probe.c \
      "$B/evidence/2026-12-10/bench.c" "$B/rgba-tail-probe.patch"
    arm-linux-gnueabihf-gcc -static -O2 -Wall -Wextra -Werror \
      -DTEST_FRAMES=8 -DTEST_WIDTH=800 -DTEST_HEIGHT=480 \
      -DTEST_RGBA_STRIDE=3200 -DTEST_TAIL_BYTES=1 \
      -Itools/cedrus-headers /tmp/tail-probe.c \
      tools/cedrus-headers/avc-headers.c \
      tools/cedrus-headers/avc-v4l2.c -o /tmp/probe-800x480-page

Use a fresh private temporary directory in actual operations. Seven
ARM variants built successfully under
~/cedrus-835-compile/rgba-create-bufs-probes-889/; SHA256SUMS there.
Host compile and plans pass, live CREATE_BUFS behavior unverified.

## Missing RGBA 90-frame kernel log (#966)

The dmesg capture for the RGBA 90-frame run was not recovered. The
committed `dmesg_rgba_90f.txt` was 0 bytes, which matches the empty-input
SHA256 (e3b0c442...b855). Its checksum therefore passed without proving that
a kernel log existed. A bounded read-only search of the Orch worktree
state for a non-empty dmesg file, and for RGBA or 90f artifacts with a
dmesg name, found none. The file is removed from `SHA256SUMS` and from the
evidence directory. The other captures and `verified-90f.json` are
unchanged. This does not change the decode, latency, or memory results
above. It does mean the kernel log cannot confirm the IRQ and allocation
behavior for that run beyond `irq_rgba_90f_before.txt` and
`irq_rgba_90f_after.txt`.
