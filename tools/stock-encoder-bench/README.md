# Stock dongle CPU-only encoder baseline (#819)

Standalone x264 API test for stock V851SE/AX1800, independent of any vendor
library or process. Exactly eight 320x240 NV12 synthetic frames, same grayscale
fixture as #813, QP26, 10 fps signalling, one thread, no B frames/lookahead,
all-IDR, repeated headers. Output is Annex B to stdout; metrics to stderr.
No device nodes are opened. This is a smoke/latency fixture, not a sustained
throughput benchmark. No target compatibility or results are implied by a
successful native build.

Files:

- `x264-smoke.c`: standalone x264 API harness; reports setup, per-frame encode
  latency, wall/CPU time, peak RSS and encoded bytes.
- `fixture.h` / `fixture-dump.c`: shared deterministic NV12 fixture and its
  host-only raw dumper (used to prove matching fixture bytes).
- `fixture.py`: independent fixture generator, verifier and JSON manifest
  (pinned SHA-256
  `73e2ab569149bfd304a3744456994228ae4c5097e43d21cc07ab8bf1127662a4`,
  921600 bytes total, 115200 bytes/frame).
- `benchmark.py`: offline host build/run/report driver with strict metrics
  validation and optional independent decoder check.
- `test-host.py`: offline host tests; no device access.

Use an independently obtained, pinned x264 source/build; never link against
the vendor's bundled private library. Native build with matching x264 headers
and library, for example:

```sh
python3 test-host.py -v

# Fixture proof (no x264 required): generate and verify the pinned fixture.
python3 fixture.py --out fixture.nv12 --manifest fixture-manifest.json
python3 fixture.py --verify fixture.nv12

# Host benchmark via pkg-config x264.
python3 benchmark.py --out-dir /tmp/stock-encoder-bench --runs 3 --require-decode

# Or against an explicit offline x264 build/static archive.
python3 benchmark.py --out-dir /tmp/stock-encoder-bench --runs 3 \
  --x264-cflags="-I/path/to/x264/include" \
  --x264-libs="/path/to/libx264.a -lpthread -lm -ldl"
```

Use `--skip-decode` only for a parser smoke; `benchmark.py` writes
`report.json` containing the pinned fixture manifest, build details, every run's
metrics and aggregate min/median/max. When ffmpeg/ffprobe are available the
default path verifies each output with the independent
`../cedrus-smoke/check-output.py --require-idr`; `--require-decode` makes
missing ffmpeg/ffprobe a hard failure. The single harness can also be built and
run directly:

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
