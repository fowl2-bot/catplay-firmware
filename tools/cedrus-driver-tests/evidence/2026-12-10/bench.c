/* SPDX-License-Identifier: MIT */
/* Original bounded single-plane V4L2 encoder smoke test; no vendor ABI. */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <linux/videodev2.h>
#include "avc-headers.h"
#include <linux/dma-buf.h>

#ifndef TEST_BUFS
#define TEST_BUFS 2
#endif
#ifndef TEST_WIDTH
#define TEST_WIDTH 800
#define TEST_HEIGHT 480
#endif
#ifndef TEST_FRAMES
#define TEST_FRAMES 90
#endif
#ifndef TEST_MAX_IMAGE
#define TEST_MAX_IMAGE (2 * 1024 * 1024)
#endif
enum { W = TEST_WIDTH, H = TEST_HEIGHT, FRAMES = TEST_FRAMES, BUFS = TEST_BUFS,
       MAX_IMAGE = TEST_MAX_IMAGE, DEADLINE_MS = 3000 };
struct mapping { void *p; size_t n; };
struct queue {
    enum v4l2_buf_type type;
    unsigned count;
    int allocated, streaming;
    struct mapping buf[BUFS];
};
static int64_t now_ms(void)
{
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) return -1;
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}
static int xio(int fd, unsigned long op, void *arg)
{
    return ioctl(fd, op, arg); /* EINTR is a failure, not an unbounded retry. */
}
static int fail(const char *where)
{
    fprintf(stderr, "%s: %s\n", where, strerror(errno));
    return -1;
}
static int invalid(const char *where)
{
    errno = EPROTO;
    return fail(where);
}
/* Eight colored columns, shifted each frame. BT.601 limited-range reference. */
static const unsigned char rgb[8][3] = {{255,0,0},{0,255,0},{0,0,255},{255,255,0},{0,255,255},{255,0,255},{255,255,255},{0,0,0}};
static const unsigned char yuv[8][3] = {{82,90,240},{145,54,34},{41,240,110},{210,16,146},{170,166,16},{107,202,222},{235,128,128},{16,128,128}};
static size_t raw_size(uint32_t fmt, size_t stride)
{
    return stride * (fmt == V4L2_PIX_FMT_NV12 ? H + H/2 : H);
}
static void fixture(unsigned char *p, size_t stride, uint32_t fmt, unsigned frame)
{
    memset(p, 0, raw_size(fmt, stride));
    if (fmt == V4L2_PIX_FMT_NV12) {
        for (unsigned x = 0; x < W; ++x)
            p[x] = yuv[((x * 8) / W + frame) % 8][0];
        for (unsigned y = 1; y < H; ++y)
            memcpy(p + y * stride, p, W);
        unsigned char *uv = p + stride * H;
        for (unsigned x = 0; x < W; x += 2) {
            unsigned i = ((x * 8) / W + frame) % 8;
            uv[x] = yuv[i][1];
            uv[x + 1] = yuv[i][2];
        }
        for (unsigned y = 1; y < H / 2; ++y)
            memcpy(uv + y * stride, uv, W);
    } else {
        for (unsigned x = 0; x < W; ++x) {
            unsigned char *q = p + x * 4;
            memcpy(q, rgb[((x * 8) / W + frame) % 8], 3);
            q[3] = 255;
        }
        for (unsigned y = 1; y < H; ++y)
            memcpy(p + y * stride, p, (size_t)W * 4);
    }
}
static int write_all(const void *p, size_t n)
{
    if (fwrite(p, 1, n, stdout) != n || fflush(stdout)) return fail("stdout");
    return 0;
}
static int emit_fixture(uint32_t fmt)
{
    size_t stride = fmt == V4L2_PIX_FMT_NV12 ? W : W*4;
    size_t n = raw_size(fmt, stride);
    unsigned char *p = malloc(n);
    if (!p) return fail("malloc");
    int rc = 0;
    for (unsigned i = 0; i < FRAMES; ++i) {
        fixture(p, stride, fmt, i);
        if (write_all(p, n)) { rc = -1; break; }
    }
    free(p);
    return rc;
}
static int configure(int fd, struct queue *q, uint32_t fmt, struct v4l2_pix_format *actual)
{
    struct v4l2_format f = { .type = q->type };
    f.fmt.pix.width = W;
    f.fmt.pix.height = H;
    f.fmt.pix.pixelformat = fmt;
    f.fmt.pix.field = V4L2_FIELD_NONE;
    if (xio(fd, VIDIOC_S_FMT, &f)) return fail("S_FMT");
    fprintf(stderr, "S_FMT type=%u width=%u height=%u fourcc=%08x stride=%u size=%u\n",
            q->type, f.fmt.pix.width, f.fmt.pix.height, f.fmt.pix.pixelformat,
            f.fmt.pix.bytesperline, f.fmt.pix.sizeimage);
    if (f.fmt.pix.width != W || f.fmt.pix.height != H ||
        f.fmt.pix.pixelformat != fmt || !f.fmt.pix.sizeimage ||
        f.fmt.pix.sizeimage > MAX_IMAGE) return invalid("unexpected negotiated format");
    *actual = f.fmt.pix;
    return 0;
}
static unsigned long g_min_avail = ULONG_MAX, g_min_memfree = ULONG_MAX,
                     g_min_cma = ULONG_MAX, g_cma_total = 0;
static char g_peak_phase[64] = "none";
static void memory_sample_ex(const char *phase, int emit)
{
    FILE *f=fopen("/proc/meminfo","r");
    if(!f){if(emit)fprintf(stderr,"mem phase=%s unavailable\n",phase);return;}
    char line[128];unsigned long avail=0,memfree=0,cma=0,cma_tot=0;
    while(fgets(line,sizeof line,f)) {
        if(sscanf(line,"MemAvailable: %lu kB",&avail)==1)continue;
        if(sscanf(line,"MemFree: %lu kB",&memfree)==1)continue;
        if(sscanf(line,"CmaFree: %lu kB",&cma)==1)continue;
        if(sscanf(line,"CmaTotal: %lu kB",&cma_tot)==1)continue;
    }
    fclose(f);
    if(cma_tot)g_cma_total=cma_tot;
    if(avail<g_min_avail){g_min_avail=avail;snprintf(g_peak_phase,sizeof g_peak_phase,"%s",phase);}
    if(memfree<g_min_memfree)g_min_memfree=memfree;
    if(cma<g_min_cma)g_min_cma=cma;
    if(emit)fprintf(stderr,"mem phase=%s available_kib=%lu cma_free_kib=%lu memfree_kib=%lu\n",phase,avail,cma,memfree);
}
static void memory_sample(const char *phase){memory_sample_ex(phase,1);}
static int allocate(int fd, struct queue *q, size_t minimum)
{
    struct v4l2_requestbuffers req = { .count = BUFS, .type = q->type,
                                       .memory = V4L2_MEMORY_MMAP };
    if (xio(fd, VIDIOC_REQBUFS, &req)) return fail("REQBUFS");
    q->allocated = 1;
    if (!req.count || req.count > BUFS) return invalid("buffer count outside budget");
    q->count = req.count;
    fprintf(stderr,"allocated type=%u count=%u minimum=%zu\n",q->type,q->count,minimum);
    for (unsigned i = 0; i < q->count; ++i) {
        struct v4l2_buffer b = { .index = i, .type = q->type, .memory = V4L2_MEMORY_MMAP };
        if (xio(fd, VIDIOC_QUERYBUF, &b)) return fail("QUERYBUF");
        if (b.length < minimum || b.length > MAX_IMAGE) return invalid("buffer length outside budget");
        void *p = mmap(NULL, b.length, PROT_READ | PROT_WRITE, MAP_SHARED, fd, b.m.offset);
        if (p == MAP_FAILED) return fail("mmap");
        q->buf[i] = (struct mapping){ p, b.length };
    }
    return 0;
}
static int enqueue(int fd, struct queue *q, unsigned i, size_t bytes, unsigned frame)
{
    struct v4l2_buffer b = { .index = i, .type = q->type, .memory = V4L2_MEMORY_MMAP,
                             .bytesused = (uint32_t)bytes, .field = V4L2_FIELD_NONE };
    b.timestamp.tv_sec = 1 + frame / 30;
    b.timestamp.tv_usec = (long)(frame % 30) * 1000000 / 30;
    if (xio(fd, VIDIOC_QBUF, &b)) return fail("QBUF");
    return 0;
}
static int stream(int fd, struct queue *q)
{
    if (xio(fd, VIDIOC_STREAMON, &q->type)) return fail("STREAMON");
    q->streaming = 1;
    return 0;
}
static int dequeue(int fd, struct queue *q, struct v4l2_buffer *b, int64_t deadline)
{
    for (;;) {
        int64_t now = now_ms();
        if (now < 0 || now >= deadline) { errno = ETIMEDOUT; return fail("frame deadline"); }
        *b = (struct v4l2_buffer){ .type = q->type, .memory = V4L2_MEMORY_MMAP };
        if (!xio(fd, VIDIOC_DQBUF, b)) {
            if (b->index >= q->count || b->bytesused > q->buf[b->index].n ||
                (b->flags & V4L2_BUF_FLAG_ERROR)) return invalid("bad dequeued buffer");
            return 0;
        }
        if (errno != EAGAIN) return fail("DQBUF");
        struct pollfd p = { .fd = fd, .events = q->type == V4L2_BUF_TYPE_VIDEO_CAPTURE ?
                                                  POLLIN : POLLOUT };
        int r = poll(&p, 1, (int)(deadline - now));
        if (r < 0) return fail("poll");
        if (!r) { errno = ETIMEDOUT; return fail("poll deadline"); }
        if (p.revents & (POLLERR | POLLHUP | POLLNVAL)) return invalid("poll device error");
    }
}
static int stop_queue(int fd, struct queue *q)
{
    int rc = 0;
    if (q->streaming && xio(fd, VIDIOC_STREAMOFF, &q->type)) rc = fail("STREAMOFF");
    for (unsigned i = 0; i < q->count; ++i)
        if (q->buf[i].n && munmap(q->buf[i].p, q->buf[i].n)) rc = fail("munmap");
    if (q->allocated) {
        struct v4l2_requestbuffers req = { .type = q->type, .memory = V4L2_MEMORY_MMAP };
        if (xio(fd, VIDIOC_REQBUFS, &req)) rc = fail("REQBUFS(0)");
    }
    return rc;
}
static int explicit_video_node(const char *s)
{
    const char prefix[] = "/dev/video";
    if (strncmp(s, prefix, sizeof(prefix)-1)) return 0;
    s += sizeof(prefix)-1;
    return *s && strspn(s, "0123456789") == strlen(s);
}
static int set_control(int fd, uint32_t id, int value)
{
    struct v4l2_control c={.id=id,.value=value};
    if(xio(fd,VIDIOC_S_CTRL,&c)) return fail("S_CTRL");
    c.value=0;
    if(xio(fd,VIDIOC_G_CTRL,&c) || c.value!=value) return invalid("control readback mismatch");
    fprintf(stderr,"control=0x%x value=%d\n",id,c.value);
    return 0;
}
static int probe_memory(int fd, unsigned type)
{
    struct v4l2_requestbuffers q={.type=type,.memory=V4L2_MEMORY_MMAP};
    if(xio(fd,VIDIOC_REQBUFS,&q))return fail("REQBUFS(0) caps");
    fprintf(stderr,"queue=%u capabilities=0x%x mmap=%u userptr=%u dmabuf=%u\n",type,q.capabilities,!!(q.capabilities&V4L2_BUF_CAP_SUPPORTS_MMAP),!!(q.capabilities&V4L2_BUF_CAP_SUPPORTS_USERPTR),!!(q.capabilities&V4L2_BUF_CAP_SUPPORTS_DMABUF));
    return 0;
}
static void probe_export(int fd, unsigned type)
{
    struct v4l2_exportbuffer e={.type=type,.index=0,.flags=O_CLOEXEC|O_RDWR};
    if(xio(fd,VIDIOC_EXPBUF,&e)){fprintf(stderr,"export queue=%u failed errno=%d\n",type,errno);return;}
    fprintf(stderr,"export queue=%u success\n",type);
    close(e.fd);
}
static int run(const char *dev, uint32_t fmt)
{
    struct queue in = { .type = V4L2_BUF_TYPE_VIDEO_OUTPUT };
    struct queue out = { .type = V4L2_BUF_TYPE_VIDEO_CAPTURE };
    struct v4l2_pix_format raw, compressed;
    struct v4l2_capability cap = {0};
    int rc = -1;
    unsigned completed = 0;
    size_t encoded_bytes = 0;
    int64_t start = now_ms();
    if (start < 0) return fail("clock");
    int fd = open(dev, O_RDWR | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return fail("open");
    struct stat st;
    if (fstat(fd, &st)) { fail("fstat"); goto done; }
    if (!S_ISCHR(st.st_mode)) { invalid("not a character device"); goto done; }
    if (xio(fd, VIDIOC_QUERYCAP, &cap)) { fail("QUERYCAP"); goto done; }
    uint32_t caps = (cap.capabilities & V4L2_CAP_DEVICE_CAPS) ? cap.device_caps : cap.capabilities;
    if ((caps & (V4L2_CAP_VIDEO_M2M | V4L2_CAP_STREAMING)) !=
                (V4L2_CAP_VIDEO_M2M | V4L2_CAP_STREAMING)) {
        invalid("requires single-plane streaming M2M"); goto done;
    }
    fprintf(stderr, "driver=%.16s card=%.32s\n", cap.driver, cap.card);
    /* Cedrus derives coded dimensions from the configured raw picture. */
    if (configure(fd, &in, fmt, &raw) ||
        configure(fd, &out, V4L2_PIX_FMT_H264, &compressed)) goto done;
    /* OUTPUT S_FMT may change CAPTURE; re-read both before allocating. */
    struct v4l2_format check = { .type = out.type };
    if (xio(fd, VIDIOC_G_FMT, &check)) { fail("G_FMT capture"); goto done; }
    compressed = check.fmt.pix;
    if (compressed.pixelformat != V4L2_PIX_FMT_H264 || compressed.width != W ||
        compressed.height != H || !compressed.sizeimage || compressed.sizeimage > MAX_IMAGE) {
        invalid("capture format changed"); goto done;
    }
    size_t min_stride = fmt == V4L2_PIX_FMT_NV12 ? W : W*4;
    size_t stride = raw.bytesperline;
    if (stride < min_stride || stride > MAX_IMAGE/H ||
        raw_size(fmt, stride) > raw.sizeimage) { invalid("invalid raw stride"); goto done; }
    fprintf(stderr, "stride=%zu raw_sizeimage=%u capture_sizeimage=%u\n",
            stride, raw.sizeimage, compressed.sizeimage);
    if (probe_memory(fd,in.type)||probe_memory(fd,out.type))goto done;
    struct v4l2_streamparm rate={.type=V4L2_BUF_TYPE_VIDEO_OUTPUT};
    rate.parm.output.timeperframe.numerator=1;
    rate.parm.output.timeperframe.denominator=30;
    if(xio(fd,VIDIOC_S_PARM,&rate)){fail("S_PARM");goto done;}
    if(set_control(fd,V4L2_CID_MPEG_VIDEO_GOP_CLOSURE,1) ||
       set_control(fd,V4L2_CID_MPEG_VIDEO_GOP_SIZE,1) ||
       set_control(fd,V4L2_CID_MPEG_VIDEO_PREPEND_SPSPPS_TO_IDR,1))goto done;
    struct avc_params ap;
    uint8_t hdr[AVC_HEADERS_MAX];
    if(avc_read_cedrus_params(fd,&ap)<0){invalid("unsupported parameter snapshot");goto done;}
    int hn=avc_write_headers(&ap,hdr,sizeof hdr);
    if(hn<0){invalid("software headers");goto done;}
    fprintf(stderr,"params=%ux%u qp=%u chroma=%d rate=%u/%u\n",ap.width,ap.height,ap.initial_qp,ap.chroma_qp_offset,ap.tick_num,ap.tick_den);
    fprintf(stderr,"headers=");for(int i=0;i<hn;i++)fprintf(stderr,"%02x",hdr[i]);fprintf(stderr,"\n");
    memory_sample("before_alloc");
    if (allocate(fd,&out,compressed.sizeimage))goto done;
    memory_sample("capture_alloc");
    if (allocate(fd,&in,raw.sizeimage))goto done;
    memory_sample("output_alloc");
    probe_export(fd,in.type);probe_export(fd,out.type);
    for (unsigned i = 0; i < out.count; ++i)
        if (enqueue(fd, &out, i, 0, 0)) goto done;
    if (stream(fd, &out)) goto done;
    memory_sample("capture_streamon");
    int64_t setup_end = now_ms();
    if (setup_end < 0) goto done;
    fprintf(stderr, "setup_ms=%" PRId64 "\n", setup_end-start);
    struct timespec pacing;
    if(clock_gettime(CLOCK_MONOTONIC,&pacing))goto done;
    int64_t pace_ns=(int64_t)pacing.tv_sec*1000000000+pacing.tv_nsec;
    for (unsigned i = 0; i < FRAMES; ++i) {
        if(i) {
            int64_t target=pace_ns+((int64_t)i*1000000000)/30;
            struct timespec deadline={.tv_sec=(time_t)(target/1000000000),.tv_nsec=(long)(target%1000000000)};
            if(clock_nanosleep(CLOCK_MONOTONIC,TIMER_ABSTIME,&deadline,NULL))goto done;
        }
        unsigned idx = i % in.count;
        memset(in.buf[idx].p, 0, raw.sizeimage);
        fixture(in.buf[idx].p, stride, fmt, i);
        int64_t t = now_ms();
        if (t < 0 || enqueue(fd, &in, idx, raw.sizeimage, i)) goto done;
        if (i == 0) { if(stream(fd,&in))goto done; memory_sample("output_streamon"); }
        struct v4l2_buffer b, used;
        if (dequeue(fd, &out, &b, t + DEADLINE_MS)) goto done;
        int64_t end = now_ms();
        if (end < 0 || !b.bytesused) { invalid("empty encoded packet"); goto done; }
        if (dequeue(fd, &in, &used, t + DEADLINE_MS)) goto done;
        if (used.index != idx) { invalid("wrong input index"); goto done; }
        if (write_all(out.buf[b.index].p, b.bytesused)) goto done;
        fprintf(stderr, "frame=%u latency_ms=%" PRId64 " bytes=%u flags=0x%x capture_index=%u\n",
                i, end-t, b.bytesused, b.flags,b.index);
        encoded_bytes += b.bytesused;
        ++completed;
        if(i==0 || i==FRAMES/2 || i==FRAMES-1)memory_sample(i==0?"first_frame":(i==FRAMES/2?"mid_run":"last_frame"));
        else { char ph[32]; snprintf(ph,sizeof ph,"frame_%u",i); memory_sample_ex(ph,0); }
        if (enqueue(fd, &out, b.index, 0, 0)) goto done;
    }
    rc = 0;
done:
    /* Stop both queues before unmapping either, even after a partial failure. */
    if (in.streaming) {
        if (xio(fd, VIDIOC_STREAMOFF, &in.type)) rc = fail("STREAMOFF output");
        in.streaming = 0;
    }
    if (out.streaming) {
        if (xio(fd, VIDIOC_STREAMOFF, &out.type)) rc = fail("STREAMOFF capture");
        out.streaming = 0;
    }
    if (stop_queue(fd, &in)) rc = -1;
    if (stop_queue(fd, &out)) rc = -1;
    memory_sample("queues_freed");
    if (close(fd)) rc = fail("close");
    memory_sample("closed");
    if (g_min_avail != ULONG_MAX)
        fprintf(stderr, "mem_peak min_available_kib=%lu min_memfree_kib=%lu min_cma_free_kib=%lu cma_total_kib=%lu peak_phase=%s\n",
                g_min_avail, g_min_memfree, g_min_cma, g_cma_total, g_peak_phase);
    struct rusage u;
    int64_t end = now_ms();
    if (!getrusage(RUSAGE_SELF, &u) && end >= 0)
        fprintf(stderr, "frames=%u encoded_bytes=%zu wall_ms=%" PRId64
                " user_us=%" PRId64 " sys_us=%" PRId64 " maxrss_kib=%ld status=%s\n",
                completed, encoded_bytes, end-start,
                (int64_t)u.ru_utime.tv_sec*1000000+u.ru_utime.tv_usec,
                (int64_t)u.ru_stime.tv_sec*1000000+u.ru_stime.tv_usec,
                u.ru_maxrss, rc ? "failed" : "unverified");
    return rc;
}
int main(int argc, char **argv)
{
    if (argc != 3 || (strcmp(argv[2], "rgba") && strcmp(argv[2], "nv12"))) {
        fprintf(stderr, "usage: %s --fixture|/dev/videoN rgba|nv12 > OUTPUT\n", argv[0]);
        return 2;
    }
    uint32_t fmt = !strcmp(argv[2], "rgba") ? V4L2_PIX_FMT_RGBA32 : V4L2_PIX_FMT_NV12;
    if (isatty(STDOUT_FILENO)) { fprintf(stderr, "refusing binary output to terminal\n"); return 2; }
    if (signal(SIGPIPE, SIG_IGN) == SIG_ERR) return 1;
    if (!strcmp(argv[1], "--fixture")) return emit_fixture(fmt) ? 1 : 0;
    if (!explicit_video_node(argv[1])) { fprintf(stderr, "explicit /dev/videoN required\n"); return 2; }
    return run(argv[1], fmt) ? 1 : 0;
}
