# Dashboard AVC comparison (#850)

Host-only Python 3.10+ / FFmpeg + ffprobe. No automatic device discovery,
device access, remote execution or changes to the active encoder harnesses.
This is a reproducible **synthetic** comparison protocol, not a production
backend selector or a head-unit compatibility test.

## Reproduce

From this directory, use a fresh output path:

```sh
python3 compare.py fixture smoke nv12 /tmp/850-smoke.nv12
python3 compare.py fixture colour yuv420p /tmp/850-colour.yuv
python3 compare.py sweep smoke /tmp/850-smoke-sweep
python3 compare.py sweep colour /tmp/850-colour-sweep
python3 compare.py inspect smoke /tmp/850-smoke-sweep/x264-qp26-gop1.h264
RUN_FFMPEG_TESTS=1 python3 -m unittest -v
```

- **smoke:** 320x240, 8 frames at 10 fps, exact #813/#819 grayscale NV12
  (verified against the existing C generator); equivalent planar YUV420
  available. Moving bright bar and neutral chroma.
- **colour:** 800x480, 60 frames at 30 fps, exact #850 comment recipe:
  Y=16+round(219*rgb/255), rgb=32+20*floor(x/100)+8*floor(y/120);
  rgb=240 within 32px marker at (12*f) mod (W-32), y<160.
  U=80+48*((floor(cx/40)+floor(cy/40)) mod 3),
  V=176-48*((floor(cx/40)+2*floor(cy/40)) mod 3).
  Non-neutral, independent U/V grids catch UV swaps and many conversion
  errors. This does not fully test an RGBA conversion path or colorimetry.
  The separate 320x240 saturated-color patch fixture from #811 is *not*
  this fixture and must not be substituted.
- Each sweep uses libx264 baseline, ultrafast, zerolatency, one thread,
  fixed QP22/26/30/34, closed GOP1, repeated headers, no B-frames;
  also QP26 GOP8/30 respectively as a deliberately incomparable size
  control. Exact command, FFmpeg version, SHA-256 and per-plane decoded
  errors are in results.json. Like #806/PR403 (CatPlay
  experiments/catplay_desktop/benchmarks/codec806), encode a common
  YUV420 source and inspect the elementary stream, not container bytes.
  No process duration is claimed as per-frame encoding time.

The independent check requires Annex B, SPS/PPS/IDR, zero forbidden bits,
strict FFmpeg decode with -xerror/-err_detect explode, contiguous packet
coverage, matching frame count/geometry, every picture in source order,
and MAE separately for Y, U, V, per frame. All-IDR means every parsed
access unit contains IDR and no other VCL type and every decoded picture
is an I/key frame, not just a reported GOP or a count of IDR NALs.
Reported probe FPS is only ffprobe's interpretation; for target comparisons
verify progressive fixed-rate VUI time_scale / (2*num_units_in_tick) across
all SPS observed by FFmpeg trace_headers. Capture negotiated FPS separately. A parsed
stream may be diagnostic-only, not necessarily eligible for comparison.

## Compare target captures

Place each unmodified capture and metadata in a separate directory:
output.h264, metrics.txt (original stderr), run.json. This uses the
existing cedrus-smoke and stock-encoder-bench stderr format. Do not
change their timing boundaries, edit metrics or repair output for ranking.
Fixture hash means the canonical planar source; input hash means the
actual tightly packed input bytes before driver-specific stride/padding.
The metadata is attested by the capture operator; it is not automatic
proof of device identity, negotiated controls, DMA allocations or input.
Record exact build and firmware identity, including kernel build ID or
hash (uname release alone is insufficient). Example template, deliberately
non-rankable until real observations replace placeholders/nulls:

```json
{
  "fixture": "smoke", "width": 320, "height": 240, "frames": 8, "fps": 10,
  "source_sha256": "actual planar fixture SHA-256",
  "input_sha256": "actual NV12 SHA-256", "input_format": "nv12",
  "output_sha256": "actual raw output SHA-256", "metrics_sha256": "actual stderr SHA-256",
  "backend": "hardware", "raw_output": true, "exit_code": 0,
  "environment": "experimental", "device": "exact physical target label",
  "kernel": "exact kernel build identifier", "firmware": "exact firmware identifier",
  "encoder_build": "encoder source/build hash", "rate_control": "CQP",
  "settings": "readback of actual controls incl QP, chroma offset, profile, level, refs, entropy",
  "profile": "Main", "color_range": "limited", "gop": 1, "b_frames": 0,
  "measurement_protocol": "legacy-smoke-v1",
  "timing_boundary": "submit_to_capture_dequeue",
  "setup_boundary": "open_to_capture_streamon",
  "wall_boundary": "process_internal_start_to_cleanup",
  "cma_free_before_kib": null, "cma_free_min_kib": null, "cma_free_after_kib": null,
  "dma_before_kib": null, "dma_peak_kib": null, "dma_after_kib": null,
  "irq_delta": null
}
```

```sh
python3 compare.py compare /tmp/hw-run /tmp/sw-run --max-mae 2 2 2 --quality-tolerance 0.5
```

Select per-plane worst-frame MAE limits and maximum mean-MAE difference
**before** comparing. The example 2/2/2, tolerance 0.5, are proposed
initial synthetic gates, not perceptual or production acceptance criteria.
Thresholds cannot exceed 12/8/8 (smoke) or 8/8/8 (colour). No
interpolation between QPs: the observed size/quality sweep is nonmonotonic.
Use matching input format, frame rate, geometry, device, kernel, firmware,
environment, rate-control mode, output profile/level and color metadata.
Encoder-specific controls/QP are recorded separately; quality matching,
rather than equal QP across implementations, is necessary.

CPU = user+system time, RSS = process maximum (not DMA). Record
measurement resolution and all individual frame durations plus median/max.
Legacy x264 uses encode-call-only microseconds, Cedrus measures
submit-to-capture-dequeue milliseconds (first frame also STREAMON).
Their frame timing is **not** directly comparable. Setup and wall
boundaries must likewise match before comparison. Use identical
measurement protocols and capture CPU/RSS, baseline/peak/after CMA and
DMA accounting, and IRQ deltas on the idle device. CMA free decrease
and DMA growth are observed system-wide values, not allocator attribution;
do not sum them or RSS as if independent. Unknown values stay null and
block a matched resource comparison rather than silently becoming zero.
The original harnesses don't measure DMA/CMA peaks; a separate approved
sampler or driver counters are required. Do not infer instantaneous peak
from before/after samples alone. A smoke-only comparison is not color
validation; even a matched color result remains synthetic. No output
from this tool establishes production head-unit acceptance.

## Staged target protocol (not authorized by this tool)

1. Coordinate with #811/#843 owner via Orch. Verify exact target and
   kernel, resource lease, idle device, bounded tmpfs, memory/IRQ baseline,
   watchdog and restoration. No installations, persistent changes,
   flash/boot changes or guessed vendor ioctls.
2. Get raw, independently decodable all-IDR smoke outputs at equivalent
   profile/range/rate control; matching quality first, then repeated
   cold/steady runs. Capture original stderr and hashes. Legacy #835 raw
   captures are corrupt and repaired variants decode but are GOP8; neither
   is eligible. Latest #811 colored all-IDR repaired captures are likewise
   diagnostic only until raw output is correct.
3. Extend active harnesses separately with a shared streaming fixture
   generator for color/dashboard sizes, identical timing boundaries,
   controlled FPS and buffer/queue semantics. Generate frames incrementally
   in target RAM (the full planar 800x480 sequence is 34,560,000 bytes;
   don't stage that whole file on a memory-constrained dongle). Repeat at
   actual display geometry and sustained frame rate, cold and warm;
   record every failed run as well as successes.
4. Keep stock V851SE 4.9.191 and AX1800 ARM/MIPS software results separate
   from the current experimental V851SE Cedrus kernel. No stock hardware
   support is established. Do not rank host x264 timings against either.
5. Only after raw correctness and repeatable resource measurements,
   validate actual vehicle picture, first-frame delay, reconnect/recovery,
   visual corruption, color/text legibility and repeated start/stop.
   Head-unit profile restrictions and fallback remain separate #820 work.

## Historical host baseline (#850 comment, FFmpeg 7.1.5)

These are recorded observations, not target results: smoke QP26 GOP1
4215 bytes versus GOP8 1345 bytes; color QP26 GOP1 169070 bytes versus
GOP30 13469 bytes. All frames decoded. The color GOP1 QP22/26/30/34
sweep was 165965/169070/147153/149036 bytes. Builds can differ.

### Independent re-run on jLap, 2026-12-08

Ubuntu FFmpeg 8.0.1-3ubuntu2 (unpacked distro binaries in a temporary
directory, no host package installation); x86-64, no target access.
800x480/30fps/60 frames, planar source SHA-256
`c8d5f3612861e1f7263251fe9e01e925929a462144936ac03dee9a233c8292fd`.

| QP | GOP | Bytes | Mean Y MAE | Mean U MAE | Mean V MAE |
|---|---|---:|---:|---:|---:|
| 22 | 1 | 163231 | .00994 | .13500 | .10960 |
| 26 | 1 | 146754 | .03847 | .24973 | .21948 |
| 30 | 1 | 131701 | .11811 | .66488 | .59871 |
| 34 | 1 | 129232 | .11195 | .79177 | .74685 |
| 26 | 30 | 12261 | .04173 | .27997 | .26478 |

All 60 decoded for each; GOP1 independently all-IDR, GOP30 not.
QP26 size ratio 11.97x. Historical size and chroma error differ;
the cause has not been isolated. Do not substitute host measurements
for target results.
