/* SPDX-License-Identifier: MIT */
#define _POSIX_C_SOURCE 200809L
#include "avc-headers.h"
#include <time.h>
#include <linux/videodev2.h>
#include <sys/ioctl.h>
#include <string.h>

int avc_read_cedrus_params(int fd, struct avc_params *out)
{
    struct v4l2_capability cap = {0};
    struct v4l2_format raw = {.type=V4L2_BUF_TYPE_VIDEO_OUTPUT};
    struct v4l2_format coded = {.type=V4L2_BUF_TYPE_VIDEO_CAPTURE};
    struct v4l2_selection crop = {.type=V4L2_BUF_TYPE_VIDEO_OUTPUT,
                                  .target=V4L2_SEL_TGT_CROP};
    struct v4l2_streamparm rate = {.type=V4L2_BUF_TYPE_VIDEO_CAPTURE};
    enum { PROFILE, LEVEL, ENTROPY, TRANSFORM, REFS, IQP, MINQP, MAXQP,
           CHROMA, SAR, COUNT };
    struct v4l2_ext_control c[COUNT] = {
        [PROFILE] = {.id=V4L2_CID_MPEG_VIDEO_H264_PROFILE},
        [LEVEL] = {.id=V4L2_CID_MPEG_VIDEO_H264_LEVEL},
        [ENTROPY] = {.id=V4L2_CID_MPEG_VIDEO_H264_ENTROPY_MODE},
        [TRANSFORM] = {.id=V4L2_CID_MPEG_VIDEO_H264_8X8_TRANSFORM},
        [REFS] = {.id=V4L2_CID_MPEG_VIDEO_MAX_REF_PIC},
        [IQP] = {.id=V4L2_CID_MPEG_VIDEO_H264_I_FRAME_QP},
        [MINQP] = {.id=V4L2_CID_MPEG_VIDEO_H264_MIN_QP},
        [MAXQP] = {.id=V4L2_CID_MPEG_VIDEO_H264_MAX_QP},
        [CHROMA] = {.id=V4L2_CID_MPEG_VIDEO_H264_CHROMA_QP_INDEX_OFFSET},
        [SAR] = {.id=V4L2_CID_MPEG_VIDEO_H264_VUI_SAR_ENABLE},
    };
    struct v4l2_ext_controls controls = {
        .which=V4L2_CTRL_WHICH_CUR_VAL, .count=COUNT, .controls=c,
    };
    if (!out || ioctl(fd, VIDIOC_QUERYCAP, &cap) ||
        strncmp((const char *)cap.driver, "cedrus", sizeof(cap.driver)) ||
        strncmp((const char *)cap.card, "cedrus-enc", sizeof(cap.card)))
        return -1;
    uint32_t caps = cap.capabilities & V4L2_CAP_DEVICE_CAPS ?
        cap.device_caps : cap.capabilities;
    if ((caps & (V4L2_CAP_VIDEO_M2M|V4L2_CAP_STREAMING)) !=
        (V4L2_CAP_VIDEO_M2M|V4L2_CAP_STREAMING) ||
        ioctl(fd, VIDIOC_G_FMT, &raw) || ioctl(fd, VIDIOC_G_FMT, &coded) ||
        ioctl(fd, VIDIOC_G_SELECTION, &crop) || ioctl(fd, VIDIOC_G_PARM, &rate) ||
        ioctl(fd, VIDIOC_G_EXT_CTRLS, &controls))
        return -1;
    struct v4l2_pix_format *r = &raw.fmt.pix, *h = &coded.fmt.pix;
    struct v4l2_fract t = rate.parm.capture.timeperframe;
    if ((r->pixelformat != V4L2_PIX_FMT_NV12 && r->pixelformat != V4L2_PIX_FMT_RGBA32) ||
        h->pixelformat != V4L2_PIX_FMT_H264 || r->field != V4L2_FIELD_NONE ||
        h->field != V4L2_FIELD_NONE || r->width != h->width ||
        r->height != h->height || crop.r.left || crop.r.top ||
        crop.r.width != r->width || crop.r.height != r->height ||
        !(rate.parm.capture.capability & V4L2_CAP_TIMEPERFRAME) ||
        !t.numerator || !t.denominator ||
        c[PROFILE].value != V4L2_MPEG_VIDEO_H264_PROFILE_MAIN ||
        c[LEVEL].value != V4L2_MPEG_VIDEO_H264_LEVEL_3_1 ||
        c[ENTROPY].value != V4L2_MPEG_VIDEO_H264_ENTROPY_MODE_CAVLC ||
        c[TRANSFORM].value || c[SAR].value || c[REFS].value != 1 ||
        c[IQP].value < 0 || c[IQP].value > 51 ||
        c[MINQP].value < 0 || c[MAXQP].value > 51 ||
        c[MINQP].value > c[MAXQP].value)
        return -1;
    int qp = c[IQP].value;
    if (qp > c[MAXQP].value) qp = c[MAXQP].value;
    if (qp < c[MINQP].value) qp = c[MINQP].value;
    struct avc_params p = {
        .width=r->width, .height=r->height, .frame_num_bits=8, .poc_bits=8,
        .refs=1, .profile_idc=77, .level_idc=31, .initial_qp=(uint32_t)qp,
        .chroma_qp_offset=c[CHROMA].value, .tick_num=t.numerator, .tick_den=t.denominator,
    };
    uint8_t verify[AVC_HEADERS_MAX];
    if (avc_write_headers(&p, verify, sizeof(verify)) < 0) return -1;
    *out = p;
    return 0;
}
