/* SPDX-License-Identifier: MIT */
/* Deterministic 320x240 NV12 eight-frame grayscale fixture shared by the
 * standalone x264 CPU baseline and its offline fixture dump/checker. */
#ifndef STOCK_ENCODER_BENCH_FIXTURE_H
#define STOCK_ENCODER_BENCH_FIXTURE_H
#include <stddef.h>
#include <stdint.h>

enum {
    FIXTURE_W = 320,
    FIXTURE_H = 240,
    FIXTURE_FRAMES = 8,
    FIXTURE_FRAME_BYTES = FIXTURE_W * FIXTURE_H * 3 / 2
};

/* BT.601 limited-range grayscale grid with a moving bright bar. This is the
 * same synthetic scene as #813: the bar exposes stale, dropped or reordered
 * frames. */
static inline unsigned fixture_luma(unsigned x, unsigned y, unsigned frame)
{
    if (x >= frame * 24 && x < frame * 24 + 24 && y < 80) return 240;
    return 24 + (x / 40) * 24 + (y / 80) * 8;
}

/* Fill actual allocated NV12 plane strides, leaving padding untouched. */
static inline void fixture_fill_nv12(uint8_t *yplane, int ystride,
                                     uint8_t *uvplane, int uvstride,
                                     unsigned frame)
{
    for (unsigned y = 0; y < FIXTURE_H; ++y)
        for (unsigned x = 0; x < FIXTURE_W; ++x)
            yplane[(size_t)y * (size_t)ystride + x] =
                (uint8_t)(16 + (219 * fixture_luma(x, y, frame) + 127) / 255);
    for (unsigned y = 0; y < FIXTURE_H / 2; ++y)
        for (unsigned x = 0; x < FIXTURE_W; ++x)
            uvplane[(size_t)y * (size_t)uvstride + x] = 128;
}
#endif
