# E230 packed RGB backing allocation (#889)

**Current driver state (#1133):** the E230 encoder does not advertise
RGBA32. TRY_FMT/S_FMT return NV12 instead, so a client must check the
returned pixelformat, as `cedrus-smoke` does. The records below describe
earlier builds that accepted RGBA. The `sizeimage` tail recommendation
stays unapplied; re-enable RGBA only after guarded hardware verification.
`test-rgba-rejected.py` checks the negotiation offline.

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

## Baseline CREATE_BUFS matrix: live results (2026-12-11)

Exact #5 FIT, no driver change. Full byte-exact artifacts in
[evidence/2026-12-11-create-bufs](evidence/2026-12-11-create-bufs/),
SHA256SUMS; all capture/metrics hashes independently matched the
strict decoder report. Kernel boot op-11135-akrxk7, first two probes
op-11136-98cwjq, remaining probes op-11137-r2ad44. The first operation
stopped safely before uploading p2 because of a transcribed SHA
typo; corrected against the original build manifest, no replay.
Strict decode op-11139-0w4tqk, recovery op-11138-8956wz.
Stage-N1 restored; no NAND writes.

| Case | Geometry | Stride | Mapped slack | Valid decoded frames | IOMMU IRQ delta |
|---|---|---:|---:|---:|---:|
| p0 | 800x480 | 3200 | 4096 | 8/8 | 0 |
| p1 | 800x480 | 3264 | 2048 | 8/8 | 0 |
| p2 | 800x496 | 3264 | 3072 | 8/8 | 0 |
| p3 | 800x464 | 3264 | 1024 | 8/8 | 0 |
| p4 | 320x240 | 1280 | 4096 | 8/8 | 0 |
| p5 | 320x240 | 1280 | 0 | 8/8 | 0 |
| p6 | 800x480 | 3200 | 0 | 1/8 | 1 |
| p6r | 800x480 NV12 | 800 | normal | 8/8 | 0 |

57/57 captured frames independently decoded, 456/456 colour patches,
maximum average Y/U/V error [1,2,2]. p0 and p1 byte-identical;
p4 and p5 byte-identical. p6's second slot read fault precisely at
0x777000 (0x600000 + 1536000), followed by successful NV12 recovery.
p5 raw input bases 0x200000 and 0x300000; logical ends 0x24b000
and 0x34b000. Trace-derived intervals are insufficient to establish
actual unmapped PTEs. A zero-slack success does not demonstrate the
absence of an overread. The smallest successful mapped slack at
800-wide geometry was 1024 bytes, not a universal read bound.

## Candidate #7: guard-page diagnostic, NOT a production patch

An existing generic Linux IOMMU DMA guard-page RFC (October 2025)
does not cover this active ARM32 legacy allocator. For this controlled
bench only, restore the exact #5 cedrus_enc.c (remove the #6
sizeimage experiment) and apply guard-diagnostic.patch, archived in
the matrix evidence directory. This patch:
* Reserves one additional IOVA page in the legacy ARM bitmap
  allocator; all existing map calls retain their original aligned
  length and address alignment. Free paths clear the same extra bit
  after unmapping, including failed allocations' unwind paths.
* In the E230 picture job configuration, checks the real IOMMU
  domain's first and last backing-page translations and the
  translation of the immediately following page. Rejects the job
  if the page boundary is not verified. Emits e230 guard records
  with the exact picture index, IOVA, backing length and translations.
  This requires page-aligned MMAP allocations on this bench; no
  imported-buffer safety or general domain support is implied.
* Does not map the guard, allocate a physical tail page, change
  image geometry, or alter the normal IOVA alignment. The guard
  consumes address space; page-table or bitmap metadata overhead
  can vary. It changes the legacy allocator globally in this
  diagnostic image, so do not ship it or apply it to the recipe.

Baseline allocator SHA256
8babb6d21a5fec2a856477d8527a1149f6e2708687c5d0570a90b1cc834c4ae9.
Patched allocator SHA256
2c5101177b5fb58ecac08d09d46a5539f209e2e88555528c5728206ee9d1558f.
Patch SHA256
ac589d0594c174a988e0427da34f96fdeb2656b6ccaa811bf42a691c31c857eb.
Image SHA256
6f645628f084fd41f64dbfc06bc29e9e294bd7b21bd9eef06781fa9ac3da07cf.
FIT SHA256
07c94fffd377e458de4d7ac9f20924f10e4afd4130c3b3c1b3a4412363f91d15.
Kernel #7 Fri Dec 11 18:08:30 AEDT 2026. Same config, DT and init
as #5; built with GCC 15.2 on jLap, job_f026e785b878. Native FIT
relocation/storage-disabled checks pass offline. All boot images
preserved separately; candidate #7 is not hardware-tested.

Host-only check on the exact patched kernel source:
    python3 -B tools/cedrus-driver-tests/test-guard-iova.py /path/to/linux
Passes extracted allocator functions against deterministic bitmap
stubs, alignment, invalid input/exhaustion, extension, nonzero base
and 1000 reserve/free reuse cycles. The host stub assumes initialized
nr_bitmaps and suppresses GCC's maybe-uninitialized warning for the
pre-existing start variable; no real kernel concurrency or PTEs tested.

Next authorized RAM-only experiment: first NV12 and padded RGBA
positive controls, then p5/p6 zero-slack and natural-slack probes.
Require each attempted job's guard record to confirm a mapped first
and last page and unmapped next page, plus actual faults/IRQ deltas
and independent decode. A guard fault in *another* allocation is a
separate finding and must stop the experiment for investigation.
Use the same bounded S3 recovery. Do not use a successful allocation
as proof of a subpage read bound, or generalize to DMA-BUF/USERPTR
before testing their separate import/mapping paths.

## Live guard matrix: candidate #7

Boot op-11163-v5v636 verified exact RAM readback and zero_nand=1.
The complete raw evidence is in evidence/2026-12-11-guard-iova.
The temporary USB network address disappeared during p2 retrieval;
the completed capture and trace were recovered over serial without
rerunning the encoder (op-11186-a8as5s). BusyBox od was absent, so
hexdump was used. Remaining cases used serial (op-11187-cqpf9e).
Recovery op-11188-ct28e0 verified installed Stage-N1; no NAND writes.

| RGBA geometry | Stride | Mapped tail | Decoded | IOMMU faults |
|---|---:|---:|---:|---:|
| 320x240 | 1280 | 0 | 8/8 | 0 |
| 320x240 | 1280 | 4096 | 8/8 | 0 |
| 800x464 | 3264 | 1024 | 8/8 | 0 |
| 800x480 | 3264 | 2048 | 8/8 | 0 |
| 800x496 | 3264 | 3072 | 8/8 | 0 |
| 800x480 | 3200 | 4096 | 8/8 | 0 |
| 800x480 | 3200 | 0 | 0/8 | 1 |

NV12 control and recovery each 8/8, zero faults. All 65 attempted
jobs verified first/last backing pages mapped and the following page
unmapped. The zero-tail 800x480 case failed on frame zero at
0x577000 (0x400000 + 1536000), master 0 read. Its zero-byte
capture is intentional evidence of no completed frame, unlike the
missing 90-frame kernel log discussed above. The 320x240 zero-tail
case succeeded with both input guards verified. Independent decoder
op-11189-ez5rr8 verified 64 frames, 512 color patches and identical
bitstreams to each successful baseline counterpart. Report SHA256
c4c7d23f27a0160464f21a0b96504e4aedb9dd7f47070aa6d73f5a4dbd59a018.
This proves geometry dependence under tested conditions, not a
universal padding length or safe imported-buffer rule.

## Next guarded experiment: distinguish width and stride

A plausible hypothesis is that the ISP fetches beyond an active
row whose width is not a multiple of 64 pixels. The existing
320-pixel success and 800-pixel fault are consistent with this,
but do not prove it. Keep all allocations page-exact, height 480,
and vary width and stride separately:

| Width | Stride (bytes) | Row slack | Logical backing | Tail slack |
|---:|---:|---:|---:|---:|
| 768 | 3072 | 0 | 1474560 | 0 |
| 768 | 3200 | 128 | 1536000 | 0 |
| 800 | 3200 | 0 | 1536000 | 0 (known fault) |
| 800 | 3328 | 128 | 1597440 | 0 |
| 832 | 3328 | 0 | 1597440 | 0 |

If the 800-wide padded-stride case succeeds, unlike the same
width with tight stride, row alignment rather than unconditional
tail padding becomes a stronger explanation. Compare the other
same-stride pairs and inspect programmed ISP width/stride units.
A separate 800/816-width pair at height 512 and stride 3264
(1671168 bytes, zero page slack) tests 64-byte row slack versus
tight rows. Use candidate #7, repeat existing controls, verify
guard records and strict decode, restore Stage-N1 after the run.
These are diagnostic probes, not a production format contract.

## Offline RGBA and reconstruction bounds audit (2026-12-18, #889)

Source audit of `0003-media-cedrus-add-v2-h264-encoder.patch` at the
current branch head (`6cece9e` base in the #889 worktree):

* `cedrus_enc_format_raw_prepare` aligns RGBA/ABGR32 bytesperline to
  64 bytes (`patch:195-199`) and sets `sizeimage = bytesperline * height`
  with only an overflow check (`patch:208-210`). E230 picture info uses
  8-pixel units and ISP stride is `bytesperline / 64` (`patch:224-249`).
  The negotiated 800x480 RGBA format is therefore stride 3200,
  sizeimage 1,536,000 (`0x177000`), an exact multiple of 4096 with no
  tail.
* The live `p6`/guard fault occurs at exactly `raw_base + 1,536,000`
  (0x00577000 in the guard trace, 0x00777000 in the unguarded first
  block), with the trace auditor reporting the raw range ends there.
  Under the row-granule hypothesis (each row fetch rounds up to 256
  bytes, not just the first row), the worst-case final extent is
  `(height - 1) * stride + ALIGN(stride, 256)` =
  `479 * 3200 + 3328 = 1,536,128`: the advertised `sizeimage` is 128
  bytes short, which is the first byte of the unmapped page when the
  mapping is page-exact.
* `test-encoder-geometry.py` now evaluates this last-row bound, not
  only the zero-page-slack heuristic. All seven recorded RGBA guard /
  CREATE_BUFS outcomes remain consistent: the page-exact 320x240
  stride 1280 case is aligned to 256 bytes (`tail=0`), padded 800-wide
  cases have page slack above their 64/128-byte tails, and both
  800x480 zero-tail mappings are 128 bytes short. Across the driver's
  16-aligned 16..4096 frmsize range, 49,152/65,536 RGBA
  `sizeimage` values and 61,440/65,536 NV12 values lack the modeled
  final-row tail; 16,384 RGBA and 4,608 NV12 mapped geometries would
  remain exposed after page alignment, while the rest are masked by
  page slack. This quantifies the model's scope and is not a hardware
  proof of the 256-byte granularity.
* Reconstruction/auxiliary allocation arithmetic is unchanged by this
  audit. The existing host tests compile the actual `rec_luma`,
  `rec_chroma`, qsub, LBC, 3D-coef and aux expressions; they now also
  assert luma >= `ALIGN(width,16) * (ALIGN(height,16)+16)`, chroma >=
  `width * height / 2`, luma+chroma <= page-aligned `rec_size`, aux
  ends after LBC, and the `lbc_line` register expression is 256-aligned
  and fits 32 bits. For 800x480 the values are rec luma 409,600 +
  chroma 204,800 = 614,400; qsub data 28,672, info 4,096, LBC offset
  32,768, LBC size 770,048, aux 802,816; 3D coef 36,864; MB-RC 4,096;
  deblock 6,400; MV 16,384; MB info 8,192. No fault was recorded in
  these extents, but `lbc_line`'s relation to `lbc_size` remains
  unverified without register readback.

**Recommended minimal fix (not applied here):** keep the logical
bytesperline/geometry unchanged and make advertised `sizeimage` cover
the last-row fetch tail, e.g. add
`ALIGN(bytesperline, 256) - bytesperline` (with overflow checking) to
the RGBA sizeimage calculation (and the same tail for the final NV12
chroma plane if the granularity is format-independent). For 800x480
RGBA this advertises 1,536,128 bytes; vb2 MMAP still page-aligns to
1,540,096 and CREATE_BUFS/import checks require at least the advertised
sizeimage. Alternatively aligning RGBA bytesperline to 256 bytes would
also remove the tail but changes the userspace stride/memory contract
and is less minimal. The 256-byte fetch granularity is still a
hypothesis (live slack only bounded the overread to <=1,024 bytes at
800-wide); verify the advertised tail with guarded hardware on MMAP,
DMA-BUF and USERPTR before treating it as a production fix or closing
#889. If it cannot be established, disable RGBA on E230.
