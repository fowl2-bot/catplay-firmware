# Cedrus E230 software SPS/PPS writer (#843)

Portable C, no allocation or device access in the writer. Produces Annex B
SPS/PPS with bounded RBSP writing and emulation prevention. Output is
unchanged on failure. The supported subset is deliberately narrow:
progressive macroblock-aligned Main/CAVLC, level 3.1, 1 reference, no
8x8 transform or cropping, initial QP 0..51, chroma QP offset 0..7.
Frame_num and POC widths are explicit; the matched E230 driver uses 8.
Timing is an optional seconds-per-frame rational; if present,
num_units_in_tick=numerator and time_scale=2*denominator.
Frame size and macroblock rate limits are checked, not peak encoded
bitrate/level conformance. Color metadata, SAR, interlacing, crop,
other profiles and changing control sets are outside this subset.

avc_read_cedrus_params() reads already negotiated G_FMT, G_SELECTION,
G_PARM and a single G_EXT_CTRLS snapshot from the SAME owned fd.
Rejects mismatches and unsupported settings, uses clamped I QP just
as the driver does. No S_FMT, control writes, allocations or streaming.
The caller must prove the exact E230 driver/version independently
and prevent settings changes between snapshot and encode. A card name
does not establish hardware variant, private frame_num/POC semantics,
or negotiated values in an unrelated context. Fixed settings must
remain stable for all slices; future PPS changes need a fresh snapshot.

avc_rebuild_stream() replaces the leading parameter sets of one
Annex B access unit with avc_write_headers() output and copies every
slice NAL byte for byte. At most one SPS and one PPS are accepted in
either order (the captured E230 prefix is corrupt: an SPS for NV12 but
a PPS for RGBA); other NAL types, duplicates, a parameter set after a
slice, a slice with forbidden_zero_bit set and capacity exhaustion are
rejected with the output untouched. Slice payloads are preserved, not
decoded or validated.

Host tests (no packages or hardware required):

    python3 test-headers.py

The no-VUI default reproduces the exact 21-byte software SPS/PPS that
decoded both #835 synthetic captures, and the 30 fps timing rational
reproduces the exact SPS/PPS captured from the E230. The original
corrupted prefix must never be considered successful. This library is
not yet wired into live capture or kernel DMA. Next integrate into a
scoped diagnostic path with known first-frame boundary, preserve slice
bytes, and validate actual raw output/IDR+P slices independently. For a
real kernel fix, do not write into a device-owned DMA buffer; confirm
the complete stream layout, buffer ownership, overflow/error
propagation and matching V4L2 header semantics before shipping. No
Yocto build or device access needed for this component.
