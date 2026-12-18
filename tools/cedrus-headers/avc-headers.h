/* SPDX-License-Identifier: MIT */
#ifndef CATPLAY_AVC_HEADERS_H
#define CATPLAY_AVC_HEADERS_H
#include <stddef.h>
#include <stdint.h>

/* Known Cedrus E230 progressive, main-profile CAVLC subset.
 * Timing is seconds/frame; 0/0 omits VUI (diagnostic only).
 * Caller must guarantee stable settings and a matching slice encoder.
 */
struct avc_params {
    uint32_t width, height, frame_num_bits, poc_bits, refs;
    uint32_t profile_idc, level_idc, entropy_cabac, transform8x8;
    uint32_t initial_qp;
    int32_t chroma_qp_offset;
    uint32_t tick_num, tick_den;
};
enum { AVC_HEADERS_MAX = 128 };
/* Returns byte length, or -1; output untouched on failure. */
int avc_write_headers(const struct avc_params *p, uint8_t *out, size_t capacity);

/* Replace the leading parameter sets of one Annex B access unit with
 * avc_write_headers(p). The input may hold at most one SPS and one PPS, in
 * either order (a corrupted E230 prefix is not trustworthy), then one or
 * more slice NALs (types 1/5); any other NAL type, duplicate or NAL after a
 * slice, and a slice with forbidden_zero_bit set, is rejected. Slice NALs
 * are copied byte for byte, including their start codes and any trailing
 * bytes. Returns byte length, or -1; output is untouched on failure.
 */
int avc_rebuild_stream(const struct avc_params *p, const uint8_t *in,
                       size_t in_len, uint8_t *out, size_t capacity);

/* Read already-negotiated, quiescent E230 encoder fd; no writes or streaming.
 * This interface does not identify the kernel build or certify E230 from the
 * card name. Caller must independently establish the matching driver version.
 * Frame_num/POC widths are private driver constants in this source stack.
 */
int avc_read_cedrus_params(int fd, struct avc_params *out);
#endif
