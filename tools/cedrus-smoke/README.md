# Standalone encoder smoke (#813)

The current E230 driver does not accept RGBA32 (#1133), so the `rgba` device
run stops at format negotiation. Use `nv12`.

Original offline-prepared diagnostic; no private libraries, persistent configuration,
automatic device probing, or boot changes. The first stage is **320x240, 8 frames,
one input in flight, at most four MMAP buffers per queue and 1 MiB per mapping**.
The fixture contains a moving bright bar over a grayscale grid. RGBA and NV12
represent the same scene. This tests geometry, luma, frame ordering and neutral
chroma, not RGB channel order, peak throughput, or production CarPlay semantics.

## Offline checks

```sh
python3 test-host.py
cc -std=c11 -O2 -Wall -Wextra -Werror -pedantic smoke.c -o smoke
./smoke --fixture nv12 > fixture.nv12
ffmpeg -nostdin -v error -f rawvideo -pixel_format nv12 -video_size 320x240 \
  -framerate 10 -i fixture.nv12 -frames:v 8 -c:v libx264 -preset ultrafast \
  -tune zerolatency -qp 26 -g 1 -threads 1 -f h264 cpu.h264
python3 check-output.py --require-idr cpu.h264
```

The host decoder checks exact frame count and dimensions, Annex B SPS/PPS/IDR,
frame ordering, and decoded luma/chroma error against the fixture. Thresholds are
smoke gates, not visual quality targets. No hardware result follows from host tests.

## Stock-first benchmark plan (no device access performed)

- V851SE stock Linux 4.9.191 previously exposed `/dev/cedar_dev`, `/dev/g2d`,
  `/dev/ion`, but no `/dev/video0`. Stock Cedar/MPI is not Cedrus V4L2.
  First establish exact kernel and ABI, and record passive node/driver inventory.
  Do not send guessed ioctl requests, load experimental modules or call private
  vendor libraries from this test. A matched public userspace implementation is
  a separate prerequisite for stock hardware encode.
- AX1800 stock MIPS32r2 LE: x264 implementation is present in both inspected
  OTA builds; no hardware encoder ABI confirmed. Start with a CPU baseline.
- Build independent, target-compatible x264 (ARM/MIPS respectively) in a
  supervised host workspace; test its ELF class, endianness, ABI and dependencies
  offline. Use the same 320x240 NV12 fixture, 8 frames, fixed QP 26, 10 fps
  signalling, one thread, zerolatency and all-IDR for the dashboard baseline.
  Keep a separate longer steady-state workload for subsequent comparison.
  A stock process must not be replaced or instrumented.
- Capture cold setup, each frame's submit-to-output latency (requires a small
  x264 API harness rather than just CLI elapsed time), wall time, process
  user/system CPU, peak RSS, before/after system memory (including CMA if
  available), driver IRQ counters, and bitstream bytes. Host-side decode and
  validate outputs. Do not infer hardware use from a library name or speed alone.
  Record actual QP/GOP/rate control and format. Compare like settings only.
- A standard V4L2 encoder, if **explicitly identified** on the stock kernel,
  can use this harness. Otherwise report unsupported on stock and do not
  conflate the result with an experimental Cedrus kernel. No alternate kernel
  boot is in the current scope.

## Live readiness gate (not satisfied by this PR)

Require an approved Orch resource lease for the identified dongle and host,
verified physical device and stock kernel/firmware, no phone/head-unit session,
confirmed tmpfs capacity and free/CMA memory, recovery/transport watchdog, an
explicitly identified encoder node and exact advertised single-plane H264 +
RGBA32 or NV12 capabilities, and permission to open the node. Stop if any of
these is missing. Do not install packages, remount, write flash, change boot
settings, or touch another process. Keep results private and volatile. Do not
automatically enumerate/open nodes.

Only after approval, for a known **compatible standard V4L2** encoder, run the
following pattern from an already verified RAM-backed directory, with an external
bounded watchdog and explicit node substituted by the operator:

```sh
timeout 45 ./smoke /dev/videoN nv12 > output.h264 2> metrics.txt
```

Copy output to the host for `check-output.py`; check kernel logs and cleanup
before repeating with RGBA. The hardware path uses current driver defaults; it
does not claim all-IDR or comparable QP. If output is delayed/reordered, headers
are separate, or the device needs multiple inputs queued, this intentionally
narrow smoke fails; do not silently drop frames or increase allocations. The
nonblocking poll deadline is 3 s per frame, not a guarantee against a stuck
kernel ioctl or blocked output. External watchdog and recovery readiness are
mandatory. A nonzero exit or a partial stream is a failed run. On normal/failure
paths it attempts both STREAMOFFs, unmaps, frees queues, and closes the FD; a
cleanup error is a failure. The output remains unverified until independently
decoded. Process RSS excludes some DMA/kernel allocations. Do not select hardware
in CatPlay production until #811 verifies per-frame IDR and header semantics.
