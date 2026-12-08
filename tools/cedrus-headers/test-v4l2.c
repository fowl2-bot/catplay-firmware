/* SPDX-License-Identifier: MIT */
/* Link avc-v4l2.c with -Dioctl=mock_ioctl. Never opens a device. */
#define _POSIX_C_SOURCE 200809L
#include "avc-headers.h"
#include <time.h>
#include <linux/videodev2.h>
#include <stdarg.h>
#include <assert.h>
#include <string.h>

enum fault { OK, WRONG_CARD, NO_CAP, BAD_FORMAT, CROP, RATE, CTRL_FAIL,
             PROFILE, LEVEL, CABAC, TRANSFORM, REFS, SAR, BAD_QP, CHROMA };
static enum fault bad;
static int calls;
int mock_ioctl(int fd, unsigned long request, ...)
{
    assert(fd == 123);
    va_list ap;
    va_start(ap, request);
    void *arg = va_arg(ap, void *);
    va_end(ap);
    ++calls;
    switch (request) {
    case VIDIOC_QUERYCAP: {
        struct v4l2_capability *p = arg;
        strcpy((char *)p->driver, "cedrus");
        strcpy((char *)p->card, bad == WRONG_CARD ? "cedrus-dec" : "cedrus-enc");
        p->capabilities = V4L2_CAP_DEVICE_CAPS;
        p->device_caps = V4L2_CAP_VIDEO_M2M | (bad == NO_CAP ? 0 : V4L2_CAP_STREAMING);
        return 0;
    }
    case VIDIOC_G_FMT: {
        struct v4l2_format *p = arg;
        p->fmt.pix.width = 320; p->fmt.pix.height = 240;
        p->fmt.pix.field = V4L2_FIELD_NONE;
        p->fmt.pix.pixelformat = p->type == V4L2_BUF_TYPE_VIDEO_OUTPUT ?
            (bad == BAD_FORMAT ? V4L2_PIX_FMT_YUYV : V4L2_PIX_FMT_NV12) : V4L2_PIX_FMT_H264;
        return 0;
    }
    case VIDIOC_G_SELECTION: {
        struct v4l2_selection *p = arg;
        assert(p->type == V4L2_BUF_TYPE_VIDEO_OUTPUT && p->target == V4L2_SEL_TGT_CROP);
        p->r.width = bad == CROP ? 318 : 320; p->r.height = 240;
        return 0;
    }
    case VIDIOC_G_PARM: {
        struct v4l2_streamparm *p = arg;
        assert(p->type == V4L2_BUF_TYPE_VIDEO_CAPTURE);
        p->parm.capture.capability = V4L2_CAP_TIMEPERFRAME;
        p->parm.capture.timeperframe.numerator = bad == RATE ? 0 : 1001;
        p->parm.capture.timeperframe.denominator = 30000;
        return 0;
    }
    case VIDIOC_G_EXT_CTRLS: {
        if (bad == CTRL_FAIL) return -1;
        struct v4l2_ext_controls *p = arg;
        assert(p->which == V4L2_CTRL_WHICH_CUR_VAL && p->count == 10);
        for (unsigned i = 0; i < p->count; ++i) {
            struct v4l2_ext_control *c = &p->controls[i];
            switch (c->id) {
            case V4L2_CID_MPEG_VIDEO_H264_PROFILE:
                c->value = bad == PROFILE ? V4L2_MPEG_VIDEO_H264_PROFILE_HIGH : V4L2_MPEG_VIDEO_H264_PROFILE_MAIN; break;
            case V4L2_CID_MPEG_VIDEO_H264_LEVEL:
                c->value = bad == LEVEL ? V4L2_MPEG_VIDEO_H264_LEVEL_4_0 : V4L2_MPEG_VIDEO_H264_LEVEL_3_1; break;
            case V4L2_CID_MPEG_VIDEO_H264_ENTROPY_MODE:
                c->value = bad == CABAC ? V4L2_MPEG_VIDEO_H264_ENTROPY_MODE_CABAC : V4L2_MPEG_VIDEO_H264_ENTROPY_MODE_CAVLC; break;
            case V4L2_CID_MPEG_VIDEO_H264_8X8_TRANSFORM: c->value = bad == TRANSFORM; break;
            case V4L2_CID_MPEG_VIDEO_MAX_REF_PIC: c->value = bad == REFS ? 2 : 1; break;
            case V4L2_CID_MPEG_VIDEO_H264_I_FRAME_QP: c->value = 44; break;
            case V4L2_CID_MPEG_VIDEO_H264_MIN_QP: c->value = bad == BAD_QP ? 41 : 10; break;
            case V4L2_CID_MPEG_VIDEO_H264_MAX_QP: c->value = 40; break;
            case V4L2_CID_MPEG_VIDEO_H264_CHROMA_QP_INDEX_OFFSET: c->value = bad == CHROMA ? 8 : 4; break;
            case V4L2_CID_MPEG_VIDEO_H264_VUI_SAR_ENABLE: c->value = bad == SAR; break;
            default: assert(0);
            }
        }
        return 0;
    }
    default: assert(0); /* No setting, buffer or streaming ioctl allowed. */
    }
    return -1;
}
int main(void)
{
    struct avc_params p;
    memset(&p, 0xa5, sizeof(p));
    assert(avc_read_cedrus_params(123, &p) == 0 && calls == 6);
    assert(p.width == 320 && p.height == 240 && p.initial_qp == 40);
    assert(p.profile_idc == 77 && p.level_idc == 31 && p.frame_num_bits == 8 && p.poc_bits == 8);
    assert(p.tick_num == 1001 && p.tick_den == 30000 && p.chroma_qp_offset == 4);
    for (bad = WRONG_CARD; bad <= CHROMA; ++bad) {
        unsigned char original[sizeof(p)];
        memset(&p, 0xa5, sizeof(p)); memcpy(original, &p, sizeof(p));
        assert(avc_read_cedrus_params(123, &p) == -1);
        assert(!memcmp(&p, original, sizeof(p)));
    }
    assert(avc_read_cedrus_params(123, NULL) == -1);
    return 0;
}
