# Dongle video engine inventory — 2026-12-08 (#808)

Offline stock OTA evidence, not a device test. Related: firmware #736/#737/#739; CatPlay #805 (bitstream topology), #806 (low-delay encoder configuration). No live radios, firmware changes, vendor code execution or publication of vendor binaries.

## Reproducible inputs

Private `catplay-reference` commit `ae51f5cadbfcb7f4478ca3662aea966de2eda254`; files under `vendor/firmware/`. The packages are unchanged vendor reference images recovered from user-supplied files, not raw NAND backups and not evidence of current installed versions. Verified SHA-256 and SquashFS offsets:

| File | SHA-256 | Rootfs offset (decimal bytes) | Compression |
|---|---|---:|---|
| `v851se/se_202507291728.swu` | `f85bf6c8630376fe52619d6de5dc9a31c7b1a046dd8873bb60c6837e3b085c60` | 9904632 | gzip |
| `ax1800/ax_202510270944.swu` | `300a6b2048270c0bd8ffd9ff58d7f125407f117188ef4125151433ceff4fb89f` | 3219520 | LZO |
| `ax1800/ax_202603120932.swu` | `ecf63d9e6d878a020fb7e204d9407c213d379eebee661816ae09de2ae9eac22e` | 3219520 | LZO |

The V851SE rootfs is a CPIO member; AX1800 OTA headers specify kernel and rootfs image sizes and MD5 values. SquashFS 4.0 superblocks at the offsets above were parsed, and all three filesystems listed successfully. Only selected executable/library entries were extracted into a private scratch directory using Debian trixie `unsquashfs` 4.6.1, with `liblzo2-2`, acquired using signed APT metadata and unpacked without installing system packages. No extracted binaries belong in this repository.

Example commands (private scratch directory; set `image` and `offset` per table):

```sh
sha256sum "$image"
unsquashfs -offset "$offset" -ll "$image"
unsquashfs -processors 1 -offset "$offset" -cat "$image" usr/lib/libsdvenc.so > libsdvenc.so
sha256sum libsdvenc.so
file libsdvenc.so
readelf -d libsdvenc.so
readelf --dyn-syms --wide libsdvenc.so
strings -a libsdvenc.so | grep -E '^/dev/(cedar_dev|g2d|ion|video|vpu|jpu)'
```

## Actual stock codec library

All three contain `usr/lib/libsdvenc.so`. This is stronger evidence than SoC feature marketing; it is not proof of a runtime call path or supported negotiated codec.

| Version | ELF | Bytes | SHA-256 |
|---|---|---:|---|
| V851SE | ARM EABI5, stripped | 1933224 | `a99a503831a6216c62aa92f19cccc0380aaafdb84390c6c2c3cbf176df8eb594` |
| AX1800 CP-only | MIPS32r2 LE, not stripped | 724396 | `26833ecdae42331d1cb49c25022644105b7d496bdd31ec23520352f257ba0583` |
| AX1800 combined | MIPS32r2 LE, stripped | 561248 | `afcf1978a68e0bd5c80343fa30faf698b296487a78bc2c18bd42178f359e1d79` |

Both AX builds export `h264_soft_new_video_encoder_handle`, `h264_soft_encode_video_frame`, `h264_soft_get_video_sps_pps`, `x264_encoder_open_152`, `x264_encoder_intra_refresh`, `h264_context_create`, and `h264_encode`. Only libc is listed as a dynamic dependency of libsdvenc. This supports the presence of a bundled software AVC encoder; no dedicated video engine path was identified in the inspected AX libraries. The `g2d_RGB32ToYUV420Ext` symbol alone does not demonstrate a hardware G2D engine. No throughput or live CarPlay codec negotiation was measured.

V851SE contains the same x264 wrapper family **plus** Allwinner vendor MPP encoder exports, including `AW_MPI_VENC_CreateChn`, `AW_MPI_VENC_SendFrame`, `AW_MPI_VENC_GetStream`, `AW_MPI_VENC_ReleaseStream`, `AW_MPI_VENC_SetFrameRate`, `AW_MPI_VENC_SetH264SliceSplit`, `AW_MPI_VENC_SetH265SliceSplit`, `AW_MPI_VENC_SetRoiCfg`, `H264EncOpen`, `H265EncOpen`, `H265EncEncode`, `VideoEncRequestIDR`, `VideoEncGetJpegParam`, `VeInitialize`, `g2d_init` and `g2d_allocMem`. Device path strings include `/dev/cedar_dev`, `/dev/g2d`, `/dev/ion`. These are static evidence of a hardware-oriented encode and graphics path with AVC/HEVC configuration APIs. Whether the hardware accepts particular profiles or concurrent channels, whether the stock relay invokes these APIs, and whether HEVC can be negotiated remain untested.

No `AW_MPI_VDEC_*`, `CreateVideoDecoder`, `InitializeVideoDecoder`, `DecodeVideoStream` or common libavcodec decode entry points were found in the selected libraries/binaries. This negative observation is bounded by the exported-symbol search; it is not proof of absence of a decoder, especially in stripped or statically linked code. The AX combined build no longer has separately named `libAirPlay.so`, `libScreenStream.so` or `libSdCarplay.so` in the listing; its `sdDongle` executable grew from 127932 to 1411044 bytes. Do not equate that packaging change with codec removal or addition. No clear HEVC negotiation evidence emerged from the inspected binaries.

## Integration implications

- V851SE: separate stock vendor ABI from CatPlay's newer kernel. Existing board notes describe `&ve`/Cedrus configuration, 64 MiB DDR2, provisional 16 MiB CMA and disabled DRM/FB; see [board configuration](V851SE-KERNEL-BOARD-2026-11-19.md). Presence of stock device nodes (see `tools/carlinkit-diag/README.md`) does not prove ioctl compatibility. Vendor MPP exports do not prove the newer kernel has equivalent encoding or G2D APIs.
- AX1800: start with encoded stream relay/switching. Software H.264 is an option for small UI regions or idle dashboard, not yet demonstrated at a useful rate for two-phone transcoding. Avoid assuming no encoder simply because the X1600 datasheet lacks a codec-engine specification.
- Decode/composite/encode is the difficult path. NV12 at 1280x720 costs ~1.32 MiB per surface; 1920x1080 costs ~2.97 MiB. Example budget of four surfaces per phone and two output surfaces is ~13.2 MiB at 720p or ~29.7 MiB at 1080p, before stride/alignment, encoder references, bitstream buffers and runtime RAM. This is an illustrative budget, not actual CMA usage or a measured requirement.
- If both sides negotiate a compatible codec, keyframe-aligned switching can avoid full-frame surfaces and transcoding. Native head-unit composition or safe compressed-domain combination would reduce the memory burden further, but requires protocol/bitstream evidence.

## Next offline tests

1. Map vendor encoding wrapper callers (`libsdvenc` dynamic imports/dlopen and screen generation); determine whether it drives the disconnected UI rather than normal projection. Identify the public BSP headers matching MPP/G2D and VE driver ABI. Do not link or distribute private firmware libraries in CatPlay.
2. Audit kernel/DTS and public V853/V851SE BSP decode drivers, especially actual HEVC decode support and hardware/driver scheduling across channels; distinguish mainline Cedrus stateless decode from vendor encoding APIs.
3. Inspect actual AVC/HEVC stream capabilities with CatPlay #805 diagnostics; compare requested display dimensions, IDR cadence, slice topology and boundary/reference constraints. Encoded passthrough does not require local decode support.
4. Design small synthetic encode/decode/G2D benchmarks and memory budgets, then later validate on hardware with explicit approval and recovery readiness. No physical two-phone test is required to develop the fixtures and analysis.

## Follow-up: local screen encoder consumer

Static consumer evidence from the same three verified OTAs resolves why the encoder is bundled. Extract `usr/lib/libSdCommon.so` using the same `unsquashfs -offset ... -cat` procedure above. SHA-256:

| Version | libSdCommon.so SHA-256 |
|---|---|
| V851SE | `7f8994c71a85f908cd24eef466a73f30b4204bee3aa101f3952384646fa93f00` |
| AX1800 CP-only | `e8c94ba18d3a9a8accb7aab48ac7e1adb81ff63acd8fc3574823354d9fb1cf9b` |
| AX1800 combined | `f59f35ca855e151bb7bdab9f7aca2807e35b1f15fb9383cf607ff49d7c3eaba5` |

- All three `sdDongle` executables have undefined dynamic symbols for the `ScreenRecord` constructor (accepting `IScreenRecordCallbacks*` and three integers) and destructor. `libSdCommon.so` defines those symbols and `ScreenRecordPrivate::run_encode_alltime`, `run_encode_parttime`, `CaptureH264Screen::getH264Data`, `new_video_encoder_handle_ext`, `encode_video_frame` and `destroy_video_encoder_handle`.
- `libSdCommon.so` imports `dlopen` and `dlsym`, and contains exact strings `/usr/lib/libsdvenc.so`, `h264_context_create`, `h264_context_destroy`, `h264_encode`, and `start lvgl app at encoder` in all three images. Thus the lack of a DT_NEEDED dependency on libsdvenc is not evidence that the encoder is unused. Dynamic loading is strongly supported; runtime invocation and exact control flow are not yet traced.
- Both AX `sdDongle` builds also export `FakeCarplay::ui_video_start`, `ui_video_stop`, `CarplayVideoDataProc`, and separate CarPlay start/stop methods. Earlier AX/V851SE `libAirPlay.so` imports `ScreenStreamSetAVCC` and `ScreenStreamProcessData`, provided by `libScreenStream.so`; the newer AX `sdDongle` incorporates AirPlay session-screen symbols. These are distinct from the local screen recorder symbols.
- All three encoder libraries define actual nonzero-size `x264_encoder_encode` and `h264_soft_encode_video_frame` functions (not merely codec names or import stubs). This is a bundled software H.264 encoder implementation, not evidence of a dedicated AX video engine or a decoder.

Reproduction without executing any vendor ELF:

```sh
readelf --dyn-syms --wide sdDongle | c++filt | grep -E 'ScreenRecord|FakeCarplay::(ui_video|CarplayVideoDataProc)'
readelf --dyn-syms --wide libSdCommon.so | c++filt | grep -E 'ScreenRecord|CaptureH264Screen|video_encoder_handle|encode_video_frame|dlopen|dlsym'
strings -a libSdCommon.so | grep -E '^(/usr/lib/libsdvenc.so|h264_context_create|h264_context_destroy|h264_encode|start lvgl app at encoder)$'
readelf --dyn-syms --wide libsdvenc.so | grep -E 'x264_encoder_encode|h264_soft_encode_video_frame|h264_context_create|h264_encode'
```

Most likely use: encoding the dongle-generated LVGL UI into AVC for a head unit expecting a projection video stream. This is substantially stronger than a library-presence inference, but is still static evidence; it does not establish ordinary iPhone projection transcoding, encoder throughput, selection of hardware versus software on V851SE, or exact conditions for starting/stopping the UI stream. Next trace `ScreenRecord` call sites and wrapper dispatch with an architecture-aware disassembler, then compare disconnected/connected stream observations without changing firmware.

## Follow-up: actual encoder dispatch, and replacement-kernel limits

Disassembled the three previously hashed libsdvenc ELFs with GNU binutils 2.44 (Debian signed APT packages `binutils-mipsel-linux-gnu` and `binutils-arm-linux-gnueabihf`, extracted into private scratch, not installed globally). No vendor code executed.

| Stock image | `h264_context_create` software-constructor call | `h264_encode` software dispatch | Software wrapper x264 call |
|---|---|---|---|
| AX CP-only | `0x835c8` loads GOT `-31824(gp)` | `0x8389c` loads `-32288(gp)` then tail-calls | `0x83104` loads `-31900(gp)` |
| AX combined | `0x77ef8` loads GOT `-31896(gp)` | `0x781cc` loads `-32320(gp)` then tail-calls | `0x77a34` loads `-31964(gp)` |
| V851SE | `0x190dc0` calls `h264_soft_new_video_encoder_handle` | `0x1918dc` calls `h264_soft_encode_video_frame` | `0x18aac4` calls `x264_encoder_encode` |

Addresses refer to ELF virtual addresses, not file offsets. MIPS GOT slots resolve respectively to the software constructor, software frame wrapper and `x264_encoder_encode` in `readelf -A`. The V851SE constructor explicitly stores zero to context offset `0x68` at `0x190d9c`, reloads that value and only branches into the hardware initialization at `0x190e2c` if nonzero. There is no intervening call/store to that field. Thus this constructor selects software unconditionally in this particular stock build. The alternative hardware branch calls G2D and the vendor MPI; `h264_encode` selects software if the software handle is non-null, otherwise it contains G2D color conversion, cache flushes, `AW_MPI_VENC_SendFrame`, `GetStream`, SPS/PPS retrieval and `ReleaseStream`. This proves that a usable-looking hardware path is compiled but not selected by the observed constructor. Other entry points, actual runtime screen-recorder invocation and the reason for disabling hardware remain unverified. Software encoding may still use a hardware-assisted color conversion when available; do not conflate that with hardware AVC encoding.

Reproduce with architecture-appropriate objdump:

```sh
for symbol in h264_context_create h264_encode h264_soft_encode_video_frame; do
    mipsel-linux-gnu-objdump -d --disassemble="$symbol" libsdvenc.so
 done
readelf -A libsdvenc.so  # MIPS GOT slots, match signed offsets from gp
# Use arm-linux-gnueabihf-objdump for the V851SE image.
```

Replacement kernel source at firmware base `a54baa3` already contains `0001-media-cedrus-add-V853-support.patch`, `0002-media-cedrus-port-Bootlin-H264-encoder-to-V853.patch`, `0003-media-cedrus-add-v2-h264-encoder.patch` under `meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/staging/media/sunxi/`. The V853 variant advertises untiled surfaces and H.264 decode; patch 2 adds H.264 encode. HEVC capability definitions shared by other SoCs do not enable HEVC on this variant. Patch 3 adds RGBA32 input and H.264 controls including force-keyframe/GOP/QP; the new path needs independent hardware validation. Board DTS enables `&ve`; the shared defconfig enables Cedrus and specifies 32 MiB CMA, while the documented Yunlian machine override reduces that to 16 MiB (resolved boot config not yet measured). DRM/FB are disabled. A prior stock runtime capture documented zero G2D/Cedar IRQ counts at capture time and a virtual framebuffer, consistent with but not proof of the software selection above. See `tools/carlinkit-diag/docs/V851SE-G2D-CEDAR-PLAN.md`.

Recommended first benchmark after an approved RAM-only boot: enumerate V4L2 formats and controls, verify RGBA32/NV12-to-H.264 and H.264-to-NV12 independently, compare output against a known synthetic frame and x264 CPU baseline, measure first-output/steady-state latency, CPU, memory and concurrent codec context behavior. Prefer the existing V4L2 API over porting the private vendor MPI ABI. Do not advertise HEVC encode/decode on this replacement kernel without capability and actual decode/encode tests. The current useful milestone is hardware-assisted dashboard generation, not dual-phone composition.

## Follow-up: practical V4L2 dashboard validation and integration

### Prior art and interface choice

Bootlin's [Cedrus encoder test utility](https://github.com/bootlin/v4l2-cedrus-enc-test) and [V3/V3s/S3 encoder work](https://bootlin.com/blog/open-source-linux-kernel-support-for-the-allwinner-v3-v3s-s3-h-264-video-encoder/comment-page-1/) are useful prior art, not V851SE hardware validation. Prefer the standard [stateful V4L2 encoder API](https://docs.kernel.org/userspace-api/media/v4l/dev-encoder.html) and stock `v4l2-ctl` for the first encoding smoke test. The decoder is a separate stateless request-API path (`H264_SLICE`); do not assume `v4l2-ctl` can feed ordinary Annex B directly to that decoder.

Our patch 2 registers a **single-plane** `V4L2_CAP_VIDEO_M2M | V4L2_CAP_STREAMING` device with `VIDEO_OUTPUT` (raw) and `VIDEO_CAPTURE` (compressed) queues. Patch 3 offers `V4L2_PIX_FMT_RGBA32` (`AB24`, R/G/B/A bytes), NV12, and H264 (Annex B). RGBA stride must be 64-byte aligned; NV12 stride 16-byte aligned. Returned format/stride/sizeimage are authoritative. Do not infer pixel byte order from a FOURCC's spelling. The driver advertises headers joined with the first encoded frame. Query minimum queue depth and actual controls; do not assume a particular buffer count, profile, or rate-control feature. Patch 4 allows USERPTR only on a translating DMA IOMMU. First use MMAP; attempt USERPTR/DMABUF only after baseline output is correct. Even direct RGBA avoids a CPU colour-conversion pass, not necessarily all memory copies.

### Small, reproducible fixtures (host only)

In a fresh scratch directory on a host with FFmpeg:

```sh
for fmt in rgba nv12; do
    ffmpeg -nostdin -v error -f lavfi -i 'testsrc=size=320x240:rate=10' \
      -frames:v 8 -threads 1 -pix_fmt "$fmt" -f rawvideo "$fmt.raw"
done
ffmpeg -nostdin -v error -f rawvideo -pixel_format rgba \
  -video_size 320x240 -framerate 10 -i rgba.raw -frames:v 8 \
  -c:v libx264 -preset ultrafast -tune zerolatency -pix_fmt yuv420p \
  -threads 1 -f h264 cpu.h264
wc -c rgba.raw nv12.raw
ffprobe -v error -count_frames -select_streams v:0 \
  -show_entries stream=width,height,pix_fmt,nb_read_frames -of default=nw=1 cpu.h264
```

Executed on an x86 host: RGBA 2,457,600 bytes, NV12 921,600 bytes; CPU output decodes as 320x240 yuv420p, eight frames. Host encoding is a fixture sanity check, not a dongle speed baseline. At these dimensions both tight input strides satisfy the patch alignments. Generate files on demand, not in Git.

### Future controlled device test — not executed

After explicit approval and an isolated RAM-only boot of the matching experimental kernel, with no active phone or head unit session, inspect `/proc/meminfo` and `/proc/interrupts`; verify `/tmp` or the chosen work directory really is tmpfs and has room. Identify the actual Cedrus **encoder** node with `v4l2-ctl --list-devices`, `-D`, `--list-formats-out`, `--list-formats`, `--list-ctrls-menus`. Do not guess `/dev/video0`. Opening the node may power the engine. If a required format or control is absent, record that result and stop rather than forcing it. Check `--try-fmt-video-out` for each raw format and the compressed capture format; account for padding and reported buffer sizes. Select a bounded buffer count at or above the driver's minima and check the CMA budget first.

Illustrative command for the selected single-plane encoder, if the enumerated formats, negotiated dimensions/stride and minimum counts match this example (consult installed `v4l2-ctl --help-streaming`):

```sh
# dev is the verified encoder node; run only in isolated RAM-only test.
timeout 20 v4l2-ctl -d "$dev" \
  --set-fmt-video=width=320,height=240,pixelformat=H264 \
  --set-fmt-video-out=width=320,height=240,pixelformat=AB24 \
  --stream-out-mmap=4 --stream-mmap=4 --stream-poll \
  --stream-from=rgba.raw --stream-to=rgba.h264 --stream-count=8
```

Repeat with NV12 and its fixture if the first test succeeds. Do not treat a successful ioctl or exit status as encode success: retrieve the synthetic output to the host, require eight decodable 320x240 frames, inspect NAL types/SPS/PPS/IDR and compare decoded colours/geometry against the source. Check driver logs for DMA/timeout errors and before/after memory and IRQ counters; release all queues/FDs on every exit. If v4l2-ctl cannot drain the last frames, use an explicit queue/drain harness rather than accepting a partial result. Then compare latency and CPU time at the dashboard's real 800x480 and 1280x720 sizes, both sparse changes and animation, with the same input and IDR cadence. Separate cold initialization from per-frame latency. Do not increase resolution/queue depth until the small test is reliable. Raw input and output stay in private RAM/scratch; no flash writes, boot changes, vendor binary execution, or active projection injection.

### CatPlay userspace integration seam

CatPlay main `11f7782d4902acfd382901b59a5598f44e72e165`: `c2a/catplay_fb/src/h264.rs` already has `H264Encoder::{update_rgba,get_headers}`; `lib.rs` aliases `H264FrameBuffer` at compile time and `c2a/catplay_c2a/src/ui/ui_renderer.rs` constructs it. Both existing x264 and OpenH264 paths force intra/IDR on each UI update. The x264 path also rewrites SPS/IDR for CarPlay semantics. Keep the current independent-frame and header contract initially; do not copy the x264-specific rewrite onto arbitrary hardware bitstreams or switch to P-frames merely because the hardware supports them. Existing cache/switching semantics need to remain intact.

A Linux-only V4L2 backend should sit behind this interface, not the phone relay. Probe codec output and actual header/IDR behaviour before selecting hardware, preserve CPU fallback when unavailable or invalid, respect stride and negotiated sizeimage, separate headers from payload exactly as expected by the current consumer, and fence fallback/reinitialization to a new independent stream with matching headers. Test hardware bitstream semantics against the existing CarPlay fixtures before enabling it by default. This avoids dependence on private MPI libraries and avoids conflating local dashboard encoding with decoding or transcoding the phone stream.
