/* SPDX-License-Identifier: MIT */
#include "avc-headers.h"
#include <limits.h>
#include <string.h>

struct bits {
    uint8_t b[64];
    unsigned int n;
    int error;
};
static void put(struct bits *b, unsigned int n, uint32_t value)
{
    if (n > 32 || n > sizeof(b->b)*8-b->n ||
        (n < 32 && (value >> n))) {
        b->error = 1;
        return;
    }
    for (unsigned int i = n; i; --i) {
        unsigned int bit = b->n++;
        b->b[bit/8] |= (uint8_t)(((value >> (i-1)) & 1u) << (7-bit%8));
    }
}
static void ue(struct bits *b, uint32_t value)
{
    if (value == UINT32_MAX) { b->error = 1; return; }
    uint32_t code = value + 1;
    unsigned int n = 0;
    for (uint32_t v = code; v; v >>= 1) ++n;
    put(b, n-1, 0);
    put(b, n, code);
}
static void se(struct bits *b, int32_t value)
{
    /* All signed values are validated and small before reaching this helper. */
    ue(b, (uint32_t)(value > 0 ? 2*value-1 : -2*value));
}
static int nal(struct bits *b, uint8_t header, uint8_t *dst, size_t cap)
{
    put(b, 1, 1);
    put(b, (8-b->n%8)%8, 0);
    if (b->error || cap < 5) return -1;
    const uint8_t start[] = {0, 0, 0, 1, header};
    memcpy(dst, start, sizeof(start));
    size_t n = sizeof(start);
    unsigned int zeros = 0;
    for (unsigned int i = 0; i < b->n/8; ++i) {
        uint8_t x = b->b[i];
        if (zeros >= 2 && x <= 3) {
            if (n == cap) return -1;
            dst[n++] = 3;
            zeros = 0;
        }
        if (n == cap) return -1;
        dst[n++] = x;
        zeros = x == 0 ? zeros+1 : 0;
    }
    return (int)n;
}

static int valid(const struct avc_params *p)
{
    if (!p || p->profile_idc != 77 || p->level_idc != 31 ||
        p->entropy_cabac || p->transform8x8 || p->refs != 1 ||
        !p->width || !p->height || p->width%16 || p->height%16 ||
        p->width > 4096 || p->height > 4096 ||
        p->frame_num_bits < 4 || p->frame_num_bits > 16 ||
        p->poc_bits < 4 || p->poc_bits > 16 ||
        p->initial_qp > 51 || p->chroma_qp_offset < 0 ||
        p->chroma_qp_offset > 7 ||
        (!!p->tick_num != !!p->tick_den) || p->tick_den > UINT32_MAX/2)
        return 0;
    uint32_t mb = (p->width/16)*(p->height/16);
    /* Main level 3.1: MaxFS=3600, MaxMBPS=108000, dimension <= sqrt(8*MaxFS). */
    return mb <= 3600 && p->width/16 <= 169 && p->height/16 <= 169 &&
        (!p->tick_num || (uint64_t)mb*p->tick_den <= (uint64_t)108000*p->tick_num);
}

int avc_write_headers(const struct avc_params *p, uint8_t *out, size_t capacity)
{
    if (!out || !valid(p)) return -1;
    struct bits s = {0}, q = {0};
    uint8_t buf[AVC_HEADERS_MAX];
    put(&s, 8, p->profile_idc);
    put(&s, 8, 0x40); /* Main constraint_set1_flag; reserved bits zero. */
    put(&s, 8, p->level_idc);
    ue(&s, 0); /* SPS id */
    ue(&s, p->frame_num_bits-4);
    ue(&s, 0); /* pic_order_cnt_type */
    ue(&s, p->poc_bits-4);
    ue(&s, p->refs);
    put(&s, 1, 0); /* gaps */
    ue(&s, p->width/16-1);
    ue(&s, p->height/16-1);
    put(&s, 1, 1); /* progressive */
    put(&s, 1, 0); /* direct_8x8_inference_flag: matches driver */
    put(&s, 1, 0); /* no cropping */
    put(&s, 1, !!p->tick_num);
    if (p->tick_num) {
        put(&s, 4, 0); /* no SAR, overscan, video signal, chroma location */
        put(&s, 1, 1); /* timing_info_present */
        put(&s, 32, p->tick_num);
        put(&s, 32, p->tick_den*2);
        put(&s, 1, 1); /* fixed_frame_rate */
        put(&s, 4, 0); /* no NAL HRD, VCL HRD, pic_struct, bitstream restriction */
    }

    ue(&q, 0); ue(&q, 0); /* PPS id, SPS id */
    put(&q, 1, 0); /* CAVLC */
    put(&q, 1, 0); /* bottom-field POC present */
    ue(&q, 0); ue(&q, 0); ue(&q, 0); /* one slice group and ref defaults */
    put(&q, 1, 0); put(&q, 2, 0); /* no weighted prediction */
    se(&q, (int32_t)p->initial_qp-26);
    se(&q, (int32_t)p->initial_qp-26); /* match driver QS */
    se(&q, p->chroma_qp_offset);
    put(&q, 1, 1); /* deblocking control present */
    put(&q, 1, 0); put(&q, 1, 0);

    int a = nal(&s, 0x67, buf, sizeof(buf));
    if (a < 0) return -1;
    int b = nal(&q, 0x68, buf+a, sizeof(buf)-(size_t)a);
    if (b < 0 || (size_t)(a+b) > capacity) return -1;
    memcpy(out, buf, (size_t)(a+b));
    return a+b;
}

/* Offset of the next Annex B start code at or after `from`, or SIZE_MAX.
 * `code` receives 3 or 4, the latter when the leading zero is part of it. */
static size_t start_code(const uint8_t *in, size_t len, size_t from, size_t *code)
{
    for (size_t i = from; i+3 <= len; ++i) {
        if (in[i] || in[i+1] || in[i+2] != 1) continue;
        if (i && !in[i-1]) { *code = 4; return i-1; }
        *code = 3; return i;
    }
    return SIZE_MAX;
}

int avc_rebuild_stream(const struct avc_params *p, const uint8_t *in,
                       size_t in_len, uint8_t *out, size_t capacity)
{
    int seen[2] = {0}, slices = 0;
    uint8_t hdr[AVC_HEADERS_MAX];
    size_t slice = SIZE_MAX, code = 0, off;
    int hlen;

    if (!out || !in || !in_len) return -1;
    hlen = avc_write_headers(p, hdr, sizeof(hdr));
    if (hlen < 0) return -1;
    off = start_code(in, in_len, 0, &code);
    if (off != 0) return -1;
    while (off != SIZE_MAX) {
        size_t nal = off + code;
        if (nal >= in_len) return -1;
        uint8_t h = in[nal];
        unsigned int type = h & 31;
        size_t next = start_code(in, in_len, nal+1, &code);
        if (type == 7 || type == 8) {
            if (slices || seen[type-7]++) return -1;
        } else if (type == 1 || type == 5) {
            if (h & 0x80) return -1;
            if (!slices) slice = off;
            ++slices;
        } else {
            return -1;
        }
        off = next;
    }
    if (!slices) return -1;
    size_t tail = in_len - slice;
    if ((size_t)hlen > capacity || tail > capacity - (size_t)hlen ||
        tail > (size_t)INT_MAX - (size_t)hlen)
        return -1;
    memcpy(out, hdr, (size_t)hlen);
    memcpy(out+hlen, in+slice, tail);
    return hlen + (int)tail;
}
