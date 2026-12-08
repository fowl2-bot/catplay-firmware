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

Offline jLap candidate encoder.fit: 9d2a33e0bf09785d5dc53b043f0bc992dbbbbf6bcacd9b16bdd442341b4f03c9.
At ~/cedrus-835-compile/ram-diag-encoder, proof.json records payload
integrity, disabled storage DTB, kernel+BSS and FIT placement, and
native pinned U-Boot relocation/fixup including allocation failure.
Init and runner are static ARM ELF. Gzip cpio is 253790 bytes; verified
exact seven entries and both executable payloads using GNU cpio. The
original boot-smoke verifier's 64 KiB host fixture limit is explicitly
expanded to 512 KiB in the private encoder verifier, not the production
builder. Actual relocation is 0x40e00000..0x40e3df5e, disjoint from
kernel, DTB, source ramdisk, FIT staging and handoff record. This is
host evidence only. No live boot, encoding, USB transfer or recovery
verified. Independent review and device approval/lease required.
