# Stock dongle CPU-only encoder baseline (#819)

Standalone x264 API test for stock V851SE/AX1800, independent of any vendor
library or process. Exactly eight 320x240 NV12 synthetic frames, same grayscale
fixture as #813, QP26, 10 fps signalling, one thread, no B frames/lookahead,
all-IDR, repeated headers. Output is Annex B to stdout; metrics to stderr.
No device nodes are opened. This is a smoke/latency fixture, not a sustained
throughput benchmark. No target compatibility or results are implied by a
successful native build.

Use an independently obtained, pinned x264 source/build; never link against
the vendor's bundled private library. Native build with matching x264 headers
and library, for example:

```sh
cc -O2 -std=c11 -Wall -Wextra -Werror x264-smoke.c $(pkg-config --cflags --libs x264) -o x264-smoke
./x264-smoke > cpu.h264 2> cpu.metrics
python3 ../cedrus-smoke/check-output.py --require-idr cpu.h264
```

Capture x264 revision/build, build configuration, compiler flags, ELF
architecture/ABI, wall and CPU time, peak RSS, initialization and per-frame
encode duration. Timing excludes fixture filling and output writes per frame;
wall includes those, setup and cleanup. Match settings to hardware before
making direct comparisons. A native no-assembly build validates the logic but
is not a representative optimized ARM/MIPS performance result.

Before any target execution, cross-build a compatible static userspace binary
and inspect its ELF machine, endianness, float ABI, ISA and interpreter/
dependencies (`readelf -h -A -l -d`). V851SE ARM Cortex-A7 and AX1800 MIPS32r2
LE require separate toolchains; validate the actual running stock
versions and ABI, not just OTA headers. A successful cross-build is not
target-compatibility proof.

## Live readiness plan (explicitly approved, tmpfs-only, no execution)

No automatic device execution. No flashing, no boot/flash changes, alternate kernels,
service/gadget changes, mounts, or persistent files.

1. Obtain explicit Orch approval for the exact device/host, transport, and
   command set; confirm stock identity and idle state.
2. Confirm tmpfs capacity and a writable tmpfs path; copy only the target
   binary there (no install).
3. Record baseline kernel memory/IRQ counters before run:
   `cat /proc/meminfo`; `cat /proc/interrupts`; `cat /proc/stat`;
   `uptime`; `uname -a` (read-only).
4. Run the approved command once with stdout/stderr captured to tmpfs; enforce
   a transport watchdog/recovery path.
5. Record the same kernel memory/IRQ counters after run and diff against
   baseline; keep the encoded bitstream/metrics only if explicitly approved.
6. Verify output independently on host with
   `python3 ../cedrus-smoke/check-output.py --require-idr cpu.h264`.
   Process RSS omits kernel/DMA buffers; report kernel counters separately.

## Native validation, 2026-12-08

Offline supervised Orch operation `op-4916-js96ar`, DawnHA x86-64, cached
upstream x264 revision `0480cb05fa188d37ae87e8f4fd8f1aea3711f7ee`
(build 165). Configured with `--enable-static --disable-cli --disable-asm
--disable-opencl --bit-depth=8 --chroma-format=420`, built with one job.
Harness compiled with GCC strict warnings. This links a static x264 archive
but the native executable still uses dynamic host libc, so this is NOT a
target-ready static binary.

- Setup 4558 us; frame 0 948 us; frames 1–7 781–853 us.
- Wall 12775 us; user 12151 us; system 1012 us; max RSS 3704 KiB.
- Output 4201 bytes; SHA-256
  `b3f3517ebcd8d7763b9aa052c36732142ef8efebb6096d8254c5f3d1b5abac99`.
- Actual output transferred to independent host and checked against
  SHA-256-matched #813 checker: eight 320x240 decoded frames, eight IDR NALs,
  eight keyframes, luma MAE 0.064–0.082, chroma MAE 0; decoded fixture pass.

Single native run, not an optimized build or device result. The cached ARM
cross compiler reports no available libc.a; a compatible static ARM/MIPS
toolchain and target ELF checks remain prerequisites. Do not copy the native
binary to the dongles.
