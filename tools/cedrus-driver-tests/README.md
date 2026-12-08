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
