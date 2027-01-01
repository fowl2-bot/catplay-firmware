# V2/E230 header-port fault injection (#835)

Run python3 tools/cedrus-driver-tests/test-header-port.py on a host
with a C compiler. It compiles the actual patched header-port helper
and job header orchestration against mock MMIO, injecting a timeout
at each poll (including final cache sync). A failed wait must stop
further header MMIO, propagate failure to the existing job error path,
and cause the next job to start with SPS/PPS and an IDR. Mock alignment
checks that length is not read while a put-bits operation is pending.
The SPS timing expression and its input guard are also checked:
V4L2 1/10 seconds per frame means num_units_in_tick=1, time_scale=20.

These are host-only source regressions, not a compiled-kernel or device
test. The observed capture-index-0 corruption remains unexplained.
The driver writes coded-buffer start/end addresses, clears bit offset
and length on every job, then emits headers through the hardware port;
there is no software prefix copy in that path. Ignored poll errors
and unsynchronized alignment reads were concrete defects, but the
same 31-byte prefix length and valid slices at the expected offset
do not establish that either defect caused the observed corruption.

For the next approved RAM-only diagnostic on the *identified* kernel:
vary the capture queue index order while holding picture format and
input fixed; record sequence, buffer index, negotiated size, and raw
prefix/IDR offset after DQBUF. A failure following index rather than
sequence narrows the hypothesis. Compare actual programmed buffer
ranges and allocation lifetimes, without reading DMA-owned memory.
When instrumentation is available, record poll results and stream-bit
length after SPS/PPS/slice and completion, with no CPU access to a
device-owned buffer. Do not substitute headers for a passing capture.
No speculative register or DMA changes in this patch.

## E230 DMA trace (#835)

An instrumented kernel built with CONFIG_DYNAMIC_DEBUG=y exposes six
dev_dbg callsites in cedrus_enc_h264_v2.c. Disabled by default.
For a separately approved, bounded RAM-only run on the identified kernel,
enable only the E230 trace format prefix through the dynamic-debug control
file (usually /sys/kernel/debug/dynamic_debug/control, alternatively
/proc/dynamic_debug/control):

    echo 'file cedrus_enc_h264_v2.c format "e230 " +p' > "$control"

Capture the kernel log during a single encoder context's short NV12 test;
disable the same callsites with -p immediately afterward (including error
paths). Do not enable globally or publish raw DMA addresses outside the
trusted diagnostic environment. Do not benchmark with tracing enabled.

Correlate pic/cap indices with DQBUF records and the raw captured bytes.
Compare coded [base, base+size) with the active MB, MV, deblock, aux and
coefficient allocation ranges. Check qdata/qinfo/lbc lie in aux and
reference addresses refer to still-live buffers; adjacent ranges are not
overlaps. The trace records DMA addresses supplied to the programming
path, not hardware readback: E230 stream and auxiliary address registers
use 256-byte units. Check alignment and expected address encoding.
Compare header bits (after successful header-port/cache sync) and done
bits against packet length; header errors must not trigger a frame.
No additional MMIO writes, DMA-owned memory reads, or new address
assumptions are introduced. The extra bit-length read is opt-in through
dynamic debug and does not establish actual DMA write destinations.

Tested on jLap against the pinned Linux 7.2.13 archive plus the four
Cedrus patches (one existing patch-4 hunk required byte-exact context
application). ARM GCC 15.2, sunxi_defconfig with IOMMU_SUPPORT and
DYNAMIC_DEBUG enabled; encoder object compiled and all six format strings
present. Source SHA256 f30adba295a282975d86afab9c4c7e650b9381df4d646e9be09260f39563ea94.
Host header-port regressions also pass. Not a production Clang/LTO kernel
build, boot, or hardware verification. Keep #835 open until raw bitstreams
pass the capture-index and decode gates.

## Offline trace correlation (#864, #835)

Run the host-only audit against the complete, ordered log of one encoder
context and one allocation lifetime. No hardware access, register writes,
booting, or firmware builds are involved.

    python3 tools/cedrus-driver-tests/audit-e230-trace.py trace.log \\
      --format nv12 --width 320 --height 240 --metrics metrics.log
    python3 tools/cedrus-driver-tests/test-e230-trace.py

The trace reader consumes the exact #459 E230 debug fields, rejects
interleaved or missing records, and correlates completion bit lengths with
DQBUF packet size and capture index when the supplied metrics have the
archived stress-harness format. It checks intended raw, coded, MB, MV,
deblock, aux, coefficient and immediately preceding reference allocations
for half-open interval overlap, 256-byte address-unit representability,
auxiliary offsets, and stable capture index identity. IOMMU page faults
are associated only with an active trace job; addresses at a known end
are reported separately from those within a known interval. Preserve raw
logs locally; DMA addresses are sensitive diagnostic information.

For a 3200-byte RGBA stride at width 800, the existing source's AVC
stride field evaluates to ceil((3200/16)/48) = 5. The ISP stride uses
3200/64 = 50 macroblocks; the corresponding pixel-based AVC candidate
is ceil(50/48) = 2, the same as 800-byte NV12. The audit reports both
values but does not establish the hardware field's unit or change it.

Exit 0 means the logged subset is internally consistent, not that the
hardware wrote to those addresses or that the capture decodes correctly.
Exit 1 flags inconsistent or incomplete traces, failed headers, IOMMU
faults or metrics mismatches; exit 2 rejects malformed input. The input
format and dimensions must be explicit. The raw interval is derived
from format/stride/height, not a measured IOMMU mapping length. The
reference check assumes the previous completed picture, not arbitrary
reference histories. Unlogged allocations (legacy reconstruction,
subpixel, hidden hardware ranges) and actual register readback are not
proved. Fault reports are hypotheses about intended address extents;
page-granularity faults and missing trace records limit attribution.
Run the independent bitstream verifier separately. The 18 synthetic
regression cases are not live hardware evidence.

## Offline decoder report validation (#852)

The archived V851SE decoder reports (`verify.json`, `verified-8f.json`,
`verified-90f.json` and `verified-matrix.json`) and their captures/metrics
can be cross-checked on a host without a device, kernel build, ffmpeg or
libavcodec:

    python3 tools/cedrus-driver-tests/verify-decoder-evidence.py
    python3 tools/cedrus-driver-tests/test-decoder-evidence.py

The verifier checks every entry in the three SHA256SUMS manifests, rejects
unlisted artifacts, parses each archived capture by the metrics packet
sizes, and requires every archived packet to be one Annex B SPS/PPS/IDR
triple with no forbidden bit. It parses the SPS/PPS to confirm the reported
dimensions and the bounded Main/CAVLC/1-ref progressive subset, and checks
report consistency (capture and metrics hashes, frame counts, capture-index
intact counts, colour-patch totals, strict-decode negative control).
Reports whose 90-frame capture was not archived are checked against the
archived metrics and recorded hashes only. This audit validates the reports
and fixture structure; it does not re-decode pixel output or replace the
live stateless decoder test still open on #852. The regression suite
mutates a small archived probe to prove hash, manifest, metrics, SPS and
report mismatches fail closed.

## Offline encoder geometry matrix (#852)

The picture-queue geometry is re-derived from the actual cedrus patch and
checked across the documented dashboard resolutions for NV12 and RGBA:

    python3 tools/cedrus-driver-tests/test-encoder-geometry.py

The check pins the raw-format stride/sizeimage expressions and the E230 ISP
picture/stride programming, fails closed if that source changes, and
cross-checks every case against the independent DMA budget model
(`tools/cedrus-budget`). It models the 256-byte row-granule hypothesis
from [E230-RGBA-TAIL.md](E230-RGBA-TAIL.md) as the worst-case final extent
`(height - 1) * stride + ALIGN(stride, 256)` and checks that model against
the seven recorded live outcomes (the 800x480 zero-tail fault, both 320x240
zero-tail successes and the padded 800-wide successes). It also quantifies
advertised `sizeimage` values lacking that tail and page-mapped geometries
still exposed across the driver's 16-aligned 16..4096 frmsize range, and
verifies that adding `ALIGN(stride, 256) - stride` covers every modeled
case. At 800x480 RGBA the advertised 1,536,000-byte sizeimage is page-exact
and 128 bytes short of the 1,536,128-byte bound. The hypothesis is a model,
not a register specification; the printed rows are candidates for the next
guarded hardware run, not proven bounds. No kernel build, device or decoder
is involved.

## Offline buffer-index diagnostics and host validation (#852)

A captured stream plus the stress-harness metrics can be attributed per
capture buffer index without a device:

    python3 tools/cedrus-driver-tests/diagnose-buffer-index.py CAPTURE METRICS
    python3 tools/cedrus-driver-tests/diagnose-buffer-index.py CAPTURE METRICS --json

The tool splits the capture by the recorded packet sizes, requires a
`capture_index` on every frame row (it fails closed when the harness did
not record one), and reports per index: packet count, intact/damaged
packets, observed NAL layouts, and for damaged packets the leading
repeated 16-bit word length and value. A packet is intact only when it
starts with Annex B at offset zero, contains a coded slice and has no
forbidden_zero_bit. Gzip captures are accepted. Exit status is 0 when
every packet is intact, 1 when damage is found and 2 for malformed
input; damage is a finding, not an error, so archived corrupt captures
still exit 1. The output says whether damage is confined to one buffer
index or spread across indexes, which distinguishes a buffer-specific
overwrite from globally broken header generation. It does not read
DMA-owned memory, decode the stream or prove the cause of the damage.

The host regression for the tool includes synthetic clean, single-index
(including nonzero) and multi-index cases, gzip and fail-closed cases,
and re-diagnoses the archived dashboard, colour and guard captures:

    python3 tools/cedrus-driver-tests/test-buffer-index.py

All self-contained offline checks run through one entry point:

    python3 tools/cedrus-driver-tests/run-host-validation.py
    python3 tools/cedrus-driver-tests/run-host-validation.py --list
    python3 tools/cedrus-driver-tests/run-host-validation.py --only buffer-index
    python3 tools/cedrus-driver-tests/run-host-validation.py --kernel-source /path/to/linux

It sequences the budget, smoke, colour/dashboard evidence, buffer-index,
decoder-evidence, encoder-geometry, E230 trace, header-port, PARA1 width,
qsub padding, RGBA32 rejection and RGBA tail-probe regressions. `test-guard-iova.py` needs
the exact patched kernel source tree and is skipped unless
`--kernel-source` is given. No hardware, kernel build or boot is involved.

## Live validation and upstream evidence

See [E230 live-validation record](E230-LIVE-VALIDATION.md), including
hash-verified raw synthetic capture fixtures, decoder reports, measured
memory and the unresolved RGBA input boundary fault.

For the controlled RGBA tail-padding result and the userspace-only
CREATE_BUFS boundary experiment, see [E230-RGBA-TAIL.md](E230-RGBA-TAIL.md).
