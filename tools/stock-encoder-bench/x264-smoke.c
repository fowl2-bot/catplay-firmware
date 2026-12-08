/* SPDX-License-Identifier: MIT */
/* Standalone CPU baseline, independent of the stock application and vendor ABI. */
#define _POSIX_C_SOURCE 200809L
#include <inttypes.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>
#include <x264.h>

enum { W=320, H=240, FRAMES=8, QP=26 };
static int64_t now_us(void)
{
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) return -1;
    return (int64_t)t.tv_sec*1000000+t.tv_nsec/1000;
}
/* Matches the NV12 grayscale fixture in #813. Fill actual allocated strides. */
static void fill(x264_picture_t *pic, unsigned frame)
{
    for (unsigned y=0; y<H; ++y)
        for (unsigned x=0; x<W; ++x) {
            unsigned rgb = x>=frame*24 && x<frame*24+24 && y<80 ?
                           240 : 24+(x/40)*24+(y/80)*8;
            pic->img.plane[0][y*pic->img.i_stride[0]+x] =
                (uint8_t)(16+(219*rgb+127)/255);
        }
    for (unsigned y=0; y<H/2; ++y)
        for (unsigned x=0; x<W; ++x)
            pic->img.plane[1][y*pic->img.i_stride[1]+x] = 128;
}
int main(int argc, char **argv)
{
    (void)argv;
    if (argc!=1 || isatty(STDOUT_FILENO)) {
        fprintf(stderr,"usage: x264-smoke > output.h264 2> metrics.txt\n");
        return 2;
    }
    if (signal(SIGPIPE,SIG_IGN)==SIG_ERR) return 1;
    int64_t start=now_us();
    if (start<0) return 1;
    int rc=1, frames=0, allocated=0;
    size_t bytes=0;
    x264_t *encoder=NULL;
    x264_picture_t pic, output;
    x264_param_t p;
    if (x264_param_default_preset(&p,"ultrafast","zerolatency")<0) return 1;
    p.i_width=W; p.i_height=H; p.i_csp=X264_CSP_NV12; p.i_bitdepth=8;
    p.i_fps_num=10; p.i_fps_den=1; p.b_vfr_input=0;
    p.i_threads=1; p.b_sliced_threads=0; p.i_sync_lookahead=0;
    p.i_bframe=0; p.i_keyint_min=1; p.i_keyint_max=1;
    p.rc.i_lookahead=0; p.rc.i_rc_method=X264_RC_CQP; p.rc.i_qp_constant=QP;
    p.b_repeat_headers=1; p.b_annexb=1; p.i_log_level=X264_LOG_ERROR;
    if (x264_param_apply_profile(&p,"baseline")<0) goto done;
    encoder=x264_encoder_open(&p);
    if (!encoder) goto done;
    x264_encoder_parameters(encoder,&p);
    fprintf(stderr,"backend=x264 build=%d width=%d height=%d threads=%d gop=%d qp=%d fps=%d/%d\n",
            X264_BUILD,p.i_width,p.i_height,p.i_threads,p.i_keyint_max,
            p.rc.i_qp_constant,p.i_fps_num,p.i_fps_den);
    if (x264_picture_alloc(&pic,X264_CSP_NV12,W,H)<0) goto done;
    allocated=1;
    if (pic.img.i_plane!=2 || pic.img.i_stride[0]<W || pic.img.i_stride[1]<W) goto done;
    int64_t setup=now_us();
    if (setup<0) goto done;
    fprintf(stderr,"setup_us=%" PRId64 "\n",setup-start);
    for (unsigned f=0; f<FRAMES; ++f) {
        fill(&pic,f);
        pic.i_pts=f;
        pic.i_type=X264_TYPE_IDR;
        x264_nal_t *nals=NULL;
        int count=0;
        int64_t t=now_us();
        if (t<0) goto done;
        int n=x264_encoder_encode(encoder,&nals,&count,&pic,&output);
        int64_t end=now_us();
        if (end<0 || n<=0 || n>1024*1024 || count<=0 || count>64 ||
            output.i_pts!=(int64_t)f || output.i_type!=X264_TYPE_IDR) goto done;
        int total=0;
        for (int i=0; i<count; ++i) {
            if (nals[i].i_payload<=0 || nals[i].i_payload>n-total) goto done;
            total+=nals[i].i_payload;
        }
        if (total!=n) goto done;
        for (int i=0; i<count; ++i)
            if (fwrite(nals[i].p_payload,1,(size_t)nals[i].i_payload,stdout)!=
                (size_t)nals[i].i_payload) goto done;
        if (fflush(stdout)) goto done;
        fprintf(stderr,"frame=%u latency_us=%" PRId64 " bytes=%d\n",f,end-t,n);
        ++frames;
        bytes+=(size_t)n;
    }
    if (x264_encoder_delayed_frames(encoder)!=0) goto done;
    rc=0;
done:
    if (allocated) x264_picture_clean(&pic);
    if (encoder) x264_encoder_close(encoder);
    struct rusage u;
    int64_t end=now_us();
    if (end>=0 && !getrusage(RUSAGE_SELF,&u))
        fprintf(stderr,"frames=%d encoded_bytes=%zu wall_us=%" PRId64
                " user_us=%" PRId64 " sys_us=%" PRId64 " maxrss_kib=%ld status=%s\n",
                frames,bytes,end-start,(int64_t)u.ru_utime.tv_sec*1000000+u.ru_utime.tv_usec,
                (int64_t)u.ru_stime.tv_sec*1000000+u.ru_stime.tv_usec,
                u.ru_maxrss,rc?"failed":"unverified");
    return rc;
}
