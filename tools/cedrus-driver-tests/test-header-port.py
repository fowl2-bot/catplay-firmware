#!/usr/bin/env python3
"""Compile the real V2 patch's header-port code against a fake MMIO engine."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
PATCH = ROOT / ("meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/staging/"
                "media/sunxi/0003-media-cedrus-add-v2-h264-encoder.patch")


def source():
    patch = PATCH.read_text()
    body = patch.split("+++ b/drivers/staging/media/sunxi/cedrus/cedrus_enc_h264_v2.c\n", 1)[1]
    body = body.split("\n--- a/", 1)[0].splitlines()
    assert all(line.startswith("+") for line in body[1:])
    assert int(body[0].split("+1,")[1].split()[0]) == len(body)-1
    return "\n".join(line[1:] for line in body[1:])


MOCK = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <errno.h>
#include <string.h>
#include <stdarg.h>
typedef uint32_t u32;
typedef uint16_t u16;
typedef uint8_t u8;
#define GENMASK(h,l) 255U
#define __fls(n) (31 - __builtin_clz(n))
#define CEDRUS_E230_AVC_STATUS 1
#define CEDRUS_E230_AVC_PUT_BITS_DATA 2
#define CEDRUS_E230_AVC_START_TRIGGER 3
#define CEDRUS_E230_AVC_STREAM_BIT_LENGTH 4
#define CEDRUS_E230_AVC_PARAM_0 5
#define CEDRUS_VE_TOP_RESET 6
#define VE_ENC_AVC_STATUS_PUT_BITS_READY 1
#define VE_ENC_AVC_STARTTRIG_NUM_BITS(n) ((n) << 8)
#define VE_ENC_AVC_STARTTRIG_TYPE_PUT_BITS 1
#define VE_ENC_AVC_PARA0_EPTB_DIS 1
#define VE_RESET_CACHE_SYNC_IDLE 1
#define VE_RESET_SYNC_IDLE 2

struct cedrus_device {
    int polls, fail_poll, reads, writes, after_failure;
    struct cedrus_device *dev;
    int timeout_stage, timeout_pending;
    bool busy, failed, fail_sync;
    u32 bits, param, pending_bits;
};
static bool cedrus_enc_h264_is_e230(struct cedrus_device *dev);
static void dev_dbg(struct cedrus_device *d, const char *fmt, ...)
{
    va_list args;
    va_start(args, fmt);
    assert(d->timeout_stage == 0);
    if (strstr(fmt, "stage=put-bits")) {
        d->timeout_stage = 1;
        d->timeout_pending = va_arg(args, unsigned int);
    } else {
        assert(strstr(fmt, "stage=cache-sync"));
        d->timeout_stage = 2;
    }
    va_end(args);
}
static int cedrus_poll(struct cedrus_device *d, u32 reg, u32 mask)
{
    (void)mask;
    d->polls++;
    if (d->polls == d->fail_poll || (reg == CEDRUS_VE_TOP_RESET && d->fail_sync)) {
        d->failed = true;
        return -ETIMEDOUT;
    }
    d->bits += d->pending_bits;
    d->pending_bits = 0;
    d->busy = false;
    return 0;
}
static void cedrus_write(struct cedrus_device *d, u32 reg, u32 val)
{
    if (d->failed) d->after_failure++;
    assert(!d->busy);
    d->writes++;
    if (reg == CEDRUS_E230_AVC_START_TRIGGER) {
        d->pending_bits = val >> 8;
        d->busy = true;
    } else if (reg == CEDRUS_E230_AVC_PARAM_0) {
        d->param = val;
    }
}
static u32 cedrus_read(struct cedrus_device *d, u32 reg)
{
    if (d->failed) d->after_failure++;
    assert(!d->busy);
    d->reads++;
    return reg == CEDRUS_E230_AVC_STREAM_BIT_LENGTH ? d->bits : d->param;
}
"""

STUBS = r"""
enum { CEDRUS_ENC_H264_STEP_START, CEDRUS_ENC_H264_STEP_SPS,
       CEDRUS_ENC_H264_STEP_PPS, CEDRUS_ENC_H264_STEP_SLICE };
struct cedrus_enc_h264_state { int step, gop_index, qp_init; };
struct cedrus_enc_h264_context {
    struct cedrus_enc_h264_state state;
    bool transform_8x8;
};
struct cedrus_enc_h264_job {
    int pic_parameter_set_id, seq_parameter_set_id, entropy_coding_mode_flag;
    int chroma_qp_index_offset;
};
#define CENDRUS_ENC_H264_NALU_TYPE_PPS 8
static u8 cedrus_enc_h264_nalu_header(u8 type, u8 ref_idc)
{
    return (ref_idc << 5) | type;
}
static bool cedrus_enc_h264_is_e230(struct cedrus_device *dev)
{
    (void)dev;
    return true;
}
struct proc { struct cedrus_device *dev; };
struct cedrus_context { struct proc *proc; void *engine_ctx; void *engine_job; };
static void cedrus_enc_h264_job_configure_sps(struct cedrus_context *ctx,
                                               struct cedrus_header_writer *w)
{
    (void)ctx;
    cedrus_enc_h264_coded_u8(w, 0x67);
    cedrus_enc_h264_coded_bit(w, 1);
    cedrus_enc_h264_coded_align(w);
}
static void cedrus_enc_h264_job_configure_slice_header(struct cedrus_context *ctx,
                                               struct cedrus_header_writer *w)
{
    (void)ctx;
    cedrus_enc_h264_coded_u8(w, 0x65);
}
"""

MAIN = r"""
int main(void)
{
    struct cedrus_device d = {0};
    d.dev = &d;
    struct proc proc = { .dev = &d };
    struct cedrus_enc_h264_context h = { .state = { .qp_init = 26 } };
    struct cedrus_enc_h264_job job = {0};
    struct cedrus_context ctx = { .proc = &proc, .engine_ctx = &h, .engine_job = &job };
    h.state.gop_index = 4;
    assert(cedrus_enc_h264_job_configure_headers(&ctx) == 0);
    assert(d.bits == 88 && !d.busy && d.param == 0 && d.timeout_stage == 0);
    assert(h.state.step == CEDRUS_ENC_H264_STEP_SLICE);
    int polls = d.polls;
    /* Fail each individual wait, including the final cache-sync wait. */
    for (int fail = 1; fail <= polls; fail++) {
        memset(&d, 0, sizeof(d));
        d.dev = &d;
        d.fail_poll = fail;
        h.state.step = CEDRUS_ENC_H264_STEP_START;
        h.state.gop_index = 4;
        assert(cedrus_enc_h264_job_configure_headers(&ctx) == -ETIMEDOUT);
        assert(d.failed && d.polls == fail && d.after_failure == 0);
        assert(d.timeout_stage == (fail == polls ? 2 : 1));
        if (fail == 1) assert(d.timeout_pending == 0);
        assert(h.state.step == CEDRUS_ENC_H264_STEP_START && h.state.gop_index == 0);
    }
    return 0;
}
"""


class HeaderPortTest(unittest.TestCase):
    def test_actual_header_helpers_with_fault_injection(self):
        code = source()
        helpers = code[code.index("struct cedrus_header_writer {"):code.index("/* Ctrl */")]
        start = code.index("static int cedrus_enc_h264_job_configure_headers")
        end = code.index("static int cedrus_enc_h264_job_configure(struct", start)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            src = path / "test.c"
            pps_start = code.index("static void cedrus_enc_h264_job_configure_pps")
            pps_end = code.index("static void\ncedrus_enc_h264_job_configure_slice_header", pps_start)
            src.write_text(MOCK + helpers + STUBS + code[pps_start:pps_end] + code[start:end] + MAIN)
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-Wno-unused-function", str(src), "-o", str(path/"test")], check=True)
            subprocess.run([str(path/"test")], check=True)

    def test_sps_vui_seconds_per_frame(self):
        code = source()
        # Check the actual emitted expressions, not the independent RBSP writer.
        start = code.index("/* Syntax element: num_units_in_tick. */")
        end = code.index("/* Syntax element: fixed_frame_rate_flag. */", start)
        block = code[start:end]
        self.assertIn("cedrus_enc_h264_coded_u32(writer, timeperframe->numerator);", block)
        self.assertIn("cedrus_enc_h264_coded_u32(writer, timeperframe->denominator * 2);", block)
        guard = code.index("timeperframe_coded.denominator > U32_MAX / 2")
        prepare = code.index("static int cedrus_enc_h264_job_prepare")
        self.assertLess(prepare, guard)
        self.assertLess(guard, code.index("state->gop_index++", prepare))


if __name__ == "__main__":
    unittest.main()
