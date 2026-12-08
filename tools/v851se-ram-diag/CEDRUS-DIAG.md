# One-shot Cedrus RAM diagnostic (#835)

Offline build: `sh tools/v851se-ram-diag/build-cedrus-runner.sh /new/private/output`.
The existing USB init is unchanged unless compiled with CEDRUS_DIAG.
The runner uses the exact archived #864 stress source, with a private
8-frame 320x240 NV12 variant at 30 fps and two buffers per queue.
It requires the diagnostic kernel release, a RAM-backed root and the
Cedrus encoder at /dev/video1 (verified driver/card); no generic shell.
ENCODE is one-shot, with a bounded child wait; failed/timeout runs are
not retried. Debug logging is enabled only for the E230 format prefix,
then disabled; captured stream and metrics are limited to 1 MiB each,
trace to 64 KiB. A stuck kernel I/O task requires device recovery.
R C 0, R M 0, R T 0 retrieve fixed capture, metrics and trace files,
respectively; each reply DATA contains up to 256 bytes of hex; advance
by decoded byte count until EOF. A transport error requires repeating
the same offset, not ENCODE. Successful exit is unverified output,
not proof of decoding correctness. No persistent storage access.

Offline jLap candidate encoder.fit: 9c105d6215b95ab54139ff272e6962cc2d8a3e8c81fcdd9f81f012e19d2262df.
At ~/cedrus-835-compile/ram-diag-encoder-rev2, proof.json records payload
integrity, disabled storage DTB, kernel+BSS and FIT placement, and
native pinned U-Boot relocation/fixup including allocation failure.
Init and runner are static ARM ELF. Gzip cpio is 254425 bytes; verified
exact seven entries and both executable payloads using GNU cpio. The
original boot-smoke verifier's 64 KiB host fixture limit is explicitly
expanded to 512 KiB in the private encoder verifier, not the production
builder. Actual relocation is 0x40e00000..0x40e3e1d9, disjoint from
kernel, DTB, source ramdisk, FIT staging and handoff record. This is
host evidence only. No live boot, encoding, USB transfer or recovery
verified. Independent review and device approval/lease required.

Rev2 supersedes rev1 (do not boot the earlier candidate). PID 1 creates
an isolated process group; if the runner fails to return, it signals
both group and child, reaps when possible and permanently stops
command service. A stuck encoder task prevents runner completion.
The runner verifies PID 1 executable identity, live DT bootargs and
disabled storage/watchdog nodes, V4L2 major and sysfs dev identity.
Retrieval applies per-file limits and bounded decimal arithmetic.
Host test-cedrus-commands.c passed with warnings as errors on both
DawnHA and jLap, including mocked timeout, kill, fail-stop, exit
status and read limits. ARM cross-compile and fresh FIT/native handoff
verification passed. No actual device tests.
