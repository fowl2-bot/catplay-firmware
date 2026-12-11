# V853/E230 codec DMA budget and scheduling (#856)

Source audit of replacement-kernel firmware base 4fe1353d20d160a0ed625fd95e05e74daf86ef34.
Host-only Python 3, no dependencies, no hardware access. Requested DMA bytes,
rounded to an assumed 4 KiB page per allocation; not measured CMA consumption.
Existing experimental board reservation is 16 MiB, total DDR2 64 MiB. The
live #852 work owns device stress and concurrent-codec verification.

## Source and scope

Under meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/staging/media/sunxi/:

- 0001-media-cedrus-add-V853-support.patch and 0002-media-cedrus-port-Bootlin-H264-encoder-to-V853.patch:
  V853 untiled H264 decoder and encoder, not HEVC. Encoder and decoder
  share the device's single v4l2_m2m_init scheduler, current context lookup,
  interrupt and 2-second watchdog; cedrus_context_job_run configures the
  selected context, then triggers the engine. Completion calls
  v4l2_m2m_buf_done_and_job_finish. Multiple contexts do not imply hardware
  parallel execution. Decoder jobs may represent slices, not whole frames.
  Per-context stream start/stop and PM references are tied to coded queues.
- Patch 2 cedrus_context_queue_init: single-plane VIDEO_OUTPUT/CAPTURE,
  dma_contig memops, MMAP and DMABUF; decoder coded source requires media
  requests. Both roles use timestamp-copy flags. Patch 4 permits USERPTR
  with translating IOMMU; it is not a compositor.
- Patch 2 cedrus_dec_format_picture_prepare / cedrus_dec_h264_setup:
  linear NV12 minimum stride 16-aligned; H264 coded input size at least
  1 KiB, caller-selected. Picture-info buffer max(18*4096 + height*128,
  130 KiB), neighbor-info 32 KiB for widths <=2048. Each used capture
  buffer lazily gets mv_col: ceil(w/16)*ceil(h/16)*32, doubled separately
  for missing direct_8x8_inference and non-frame-only SPS.
- Patch 2 cedrus_enc_format_coded_prepare: fixed 1 MiB per compressed
  output slot, chosen for 16 MiB CMA bring-up. It is not a measured maximum
  encoded frame size. Picture-buffer init allocates engine_buffer and calls
  engine buffer setup for every picture slot, independent of raw import.
- Patch 3 (0003-media-cedrus-add-v2-h264-encoder.patch):
  cedrus_enc_h264_setup allocates per-context macroblock, MV, MB-RC (PR592) and E230
  deblock buffers. cedrus_enc_h264_buffer_setup allocates per-picture
  subpixel, reconstruction, E230 qsub/LBC and 3D coefficient buffers.
  The model mirrors these formulae, including individual page rounding
  and the contiguous qsub/LBC allocation. Raw NV12 stride 16-aligned,
  RGBA32 64-aligned. E230 is selected by the V853 DT compatible.

## Scenario examples

Run:

    python3 -B tools/cedrus-budget/test-budget.py
    python3 -B tools/cedrus-budget/budget.py --width 800 --height 480 \
        --decoders 2 --decoder-width 400 --decoder-height 480

Defaults: two encoder picture and two compressed capture slots; four
picture and two 256 KiB compressed slots per decoder. Both decoder
contexts use identical input geometry. Model assumes progressive
direct-8x8 streams, linear minimum stride, no additional DMA scratch
unless supplied using --extra-dma-kib, and all decode slots used.
Direct active encoder/decoder calls validate positive queue counts (1..64);
scenario-level zero queue counts disable the corresponding encoder.

| Encoder | Decoder geometry and count | 3 pictures/decoder | 4 | 6 |
|---|---|---:|---:|---:|
| 800x480 | 2 x 400x480 | 9.06 | 9.66 | 10.87 |
| 800x480 | 2 x 800x480 | 10.84 | 12.04 | 14.43 |
| 1280x720 | 2 x 640x720 | 17.04 | 18.48 | 21.35 |
| 1280x720 | 2 x 1280x720 | 21.33 | 24.20 | 29.93 |

Units MiB of estimated requested DMA allocations. This is not a bound on
real CMA usage: allocator alignment, fragmentation, negotiated stride and
sizeimage, IOMMU, lazy allocation, driver/version changes, imported buffer
backing, CPU RAM, other consumers and compositor scratch can change it.
No claim that a phone accepts a given input geometry or that the codec
can meet a given frame rate. Both H264 engines advertise 16-pixel width/height steps (patch 2
cedrus_dec_h264_frmsize and patch 3 cedrus_enc_h264_frmsize). The
model requires negotiated multiples of 16, limited to 16..2048.
For example, a 642x480 request is rejected; supply actual negotiated
dimensions (e.g. 656x480 if returned). For nominal 1080p use the
actual coded height (e.g. 1088), not the visible crop height.
Supply returned raw bytesperline via --encoder-stride / --decoder-stride
when larger than the minimum; mismatched shared strides are rejected.
Linear NV12 uses luma + luma/2 in both roles. The decoder's separate
NV12_32L32 branch rounds height to 32 and chroma height to 64; that
tiled layout is explicitly outside this model.

--shared N subtracts only N identical existing decoder NV12 backing
allocations; all encoder private allocations remain. This is a direct
single-picture forwarding experiment, NOT a two-picture composition path.
The model rejects shared RGBA and geometry mismatch. It cannot establish
stride/sizeimage/modifier compatibility or reference ownership. Actual
matching layout and producer/consumer lifetime must be proven.

## Scheduling, reference lifetime and measurement

Do not equate the volatile advertised MIN_BUFFERS_FOR_OUTPUT default 1
with a safe production queue depth. In patch 3 job_finish a completed
picture updates rec_last_dma, subpix_last_dma, e230_qsub/LBC/3d-coef last
addresses. P-frame job_configure reads previous picture auxiliary state
while writing current slot. For predictive encode, do not reuse the
previous-reference slot as the current output; at minimum alternate
distinct picture slots and verify correct decoded output, including
start/stop and reference recovery. For all-IDR, one-slot operation is
only a candidate to qualify, not yet supported by this evidence. Existing
4+4 smoke runs showed buffer-index-specific header corruption.

For decoding, hold every capture picture still named by the userspace
H264 DPB (reference timestamp), independently of presentation or encoder
completion. For shared surfaces retain ownership until both codec roles
and any compositor release the surface; never requeue a decoder buffer
while it is a reference or another consumer is reading. CPU mappings
need DMA_BUF_IOCTL_SYNC START/END around CPU access. This does not replace
device completion or fences. First establish actual matching width,
height, crop, pixel layout, stride, plane offset and sizeimage. Use
separate encoder output surfaces for composition, not decoder DPB surfaces
as writable render targets.

Suggested #852 device sequence (RAM-only, approved lease):
1. Independent encoder and stateless H264 decoder correctness, baseline
   MMAP; log returned REQBUFS counts and all negotiated formats; record
   CmaFree before REQBUFS, after each queue, STREAMON, first/full use, and
   after STREAMOFF/REQBUFS(0)/close. Track total RAM too.
2. Try encoder 2+2 all-IDR, then alternate slots for predictive encode.
   Qualify 1+1 all-IDR only after correctness; no header repair in
   production ranking. Sweep at 320x240 then 800x480. Record allocation
   failures without aggressive retries or assuming 16 MiB is all free.
3. Independent decoder at low depth with one-reference progressive H264,
   then one decoder plus encoder interleaved on different fds, then two
   decoder contexts and encoder. Vary decode slices and frame cadence.
   Trace per-context enqueue, engine start, IRQ and completion where
   available; userspace submit-to-dequeue includes queueing and is not
   hardware service time. Verify per-source frame markers, bitstream
   output, fair progress, worst latency, errors and memory recovery.
4. Same-format decoder export to encoder import with explicit lifetime
   accounting; compare with independently allocated buffers. Do not
   claim composition from aliasing. Then CPU NV12 region copy into
   encoder-owned surfaces at native split region dimensions. Evaluate
   hardware G2D only if a usable driver/API exists; replacement kernel
   DRM/FB disabled, stock vendor /dev/g2d evidence is not equivalent.
5. Test 800x480 output with each source requested at 400x480 or another
   compatible region geometry. Avoid upscaling/extra surfaces if feasible;
   actual negotiated dimensions and aspect ratio may differ. Reject
   720p or larger by default under the current budget until measured
   allocation and reserve headroom support it.

The hardware work remains #852; this tool is a design input, not a new
driver, codec harness, live result, or admission controller.

The E230 quarter-resolution allocation floor now includes the stock padding
minimum; see ../cedrus-driver-tests/E230-QSUB-PADDING.md. The model preserves
old per-region page-rounded sizes where already sufficient.
