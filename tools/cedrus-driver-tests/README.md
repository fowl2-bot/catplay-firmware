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
