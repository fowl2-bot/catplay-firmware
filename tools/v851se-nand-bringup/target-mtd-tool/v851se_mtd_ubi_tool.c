/*
 * v851se_mtd_ubi_tool.c
 *
 * Freestanding ARMv7 (Linux 7.2.13-c2a, EABI) MTD flash writer, verifier and
 * UBI volume initializer for the V851SE + FORESEE F35SQA001G SPI-NAND
 * (writesize=2048, erasesize=131072, oobsize=64).
 *
 * IRONCLAD secure_storage guard (enforced before ANY O_RDWR open or
 * MEMERASE):
 *   - /dev/mtd2 is hard-refused,
 *   - any partition whose /sys/class/mtd/mtdN/name matches "secure_storage"
 *     (case-insensitive, normalized) is hard-refused,
 *   - any partition whose sysfs offset range overlaps
 *     [0x00400000, 0x00500000) is hard-refused,
 *   - every write/erase command must pass --expect-name/--expect-size and
 *     both must match MEMGETINFO/sysfs exactly before a single block is
 *     erased, plus the kernel MTD_WRITEABLE flag is honoured.
 *
 * UAPI structs and ioctl numbers below are _Static_asserted against the
 * target kernel headers (include/uapi/mtd/mtd-abi.h, include/uapi/mtd/ubi-user.h
 * of 7.2.13-c2a):
 *   MEMGETINFO      0x80204d01  struct mtd_info_user          (32 bytes)
 *   MEMERASE        0x40084d02  struct erase_info_user        (8 bytes)
 *   MEMGETBADBLOCK  0x40084d0b  __kernel_loff_t               (8 bytes)
 *   UBI_IOCATT      0x40186f40  struct ubi_attach_req        (24 bytes)
 *   UBI_IOCDET      0x40046f41  __s32
 *   UBI_IOCMKVOL    0x40986f00  struct ubi_mkvol_req (packed,152 bytes)
 *
 * Build (target ARMv7):  see build.sh
 * Build (host unit test): gcc -DHOST_TEST test_v851se_mtd_ubi_tool.c
 *   The host build provides mock_open/mock_read/mock_write/mock_close/
 *   mock_ioctl/mock_lseek backed by a synthetic flash buffer and a mock
 *   /sys/class/mtd tree.
 */

#ifdef HOST_TEST
#include <stddef.h>
#include <stdint.h>
#include <string.h>

int tool_main(int argc, char **argv);

/* Implemented by test_v851se_mtd_ubi_tool.c (synthetic backing flash).
 * Each mock returns MOCK_NOT_MINE for paths/fds it does not own so the
 * wrapper falls back to the real libc call (host_*_raw below). */
#define MOCK_NOT_MINE (-4096)
long mock_open(const char *path, long flags, long mode);
long mock_read(long fd, void *buf, long count);
long mock_write(long fd, const void *buf, long count);
long mock_close(long fd);
long mock_ioctl(long fd, unsigned long req, void *arg);
long mock_lseek(long fd, long offset, long whence);
#else
typedef unsigned char uint8_t;
typedef unsigned short uint16_t;
typedef unsigned int uint32_t;
typedef signed int int32_t;
typedef signed short int16_t;
typedef signed char int8_t;
typedef unsigned long long uint64_t;
typedef signed long long int64_t;
typedef unsigned long size_t;

#define NULL ((void *)0)

enum {
    SYS_READ = 3, SYS_WRITE = 4, SYS_OPEN = 5, SYS_CLOSE = 6,
    SYS_LSEEK = 19, SYS_IOCTL = 54, SYS_EXIT_GROUP = 248
};

static long syscall6(long number, long a, long b, long c, long d, long e, long f)
{
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d;
    register long r4 __asm__("r4") = e;
    register long r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = number;
    __asm__ volatile("svc #0" : "+r"(r0)
                     : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7)
                     : "memory", "cc");
    return r0;
}

static long syscall3(long n, long a, long b, long c)
{
    return syscall6(n, a, b, c, 0, 0, 0);
}

void *memcpy(void *dst, const void *src, size_t n)
{
    uint8_t *d = dst;
    const uint8_t *s = src;
    for (size_t i = 0; i < n; i++)
        d[i] = s[i];
    return dst;
}

void *memmove(void *dst, const void *src, size_t n)
{
    uint8_t *d = dst;
    const uint8_t *s = src;
    if (d < s) {
        for (size_t i = 0; i < n; i++)
            d[i] = s[i];
    } else {
        for (size_t i = n; i > 0; i--)
            d[i - 1] = s[i - 1];
    }
    return dst;
}

void *memset(void *dst, int c, size_t n)
{
    uint8_t *d = dst;
    for (size_t i = 0; i < n; i++)
        d[i] = (uint8_t)c;
    return dst;
}

int memcmp(const void *a, const void *b, size_t n)
{
    const uint8_t *x = a;
    const uint8_t *y = b;
    for (size_t i = 0; i < n; i++) {
        if (x[i] != y[i])
            return (int)x[i] - (int)y[i];
    }
    return 0;
}

/*
 * ARM EABI division helpers. -nostdlib links no libgcc, and plain ARMv7-A
 * code generation may call these for division by runtime divisors (all
 * constant divisors in this file are folded by the compiler).
 */
static uint32_t udivmod32(uint32_t n, uint32_t d, uint32_t *rem)
{
    uint32_t q = 0, r = 0;
    if (d == 0) {
        *rem = n;
        return 0;
    }
    for (int i = 31; i >= 0; i--) {
        r = (r << 1) | ((n >> i) & 1u);
        if (r >= d) {
            r -= d;
            q |= (1u << i);
        }
    }
    *rem = r;
    return q;
}

uint32_t __aeabi_uidiv(uint32_t n, uint32_t d)
{
    uint32_t r;
    return udivmod32(n, d, &r);
}

uint64_t __aeabi_uidivmod(uint32_t n, uint32_t d)  /* q in r0, r in r1 */
{
    uint32_t r;
    uint32_t q = udivmod32(n, d, &r);
    return (uint64_t)q | ((uint64_t)r << 32);
}

static int32_t idivmod32(int32_t n, int32_t d, int32_t *rem)
{
    uint32_t un = (n < 0) ? -(uint32_t)n : (uint32_t)n;
    uint32_t ud = (d < 0) ? -(uint32_t)d : (uint32_t)d;
    uint32_t ur;
    uint32_t uq = udivmod32(un, ud, &ur);
    int neg = (n < 0) ^ (d < 0);
    *rem = (n < 0) ? -(int32_t)ur : (int32_t)ur;
    return neg ? -(int32_t)uq : (int32_t)uq;
}

int32_t __aeabi_idiv(int32_t n, int32_t d)
{
    int32_t r;
    return idivmod32(n, d, &r);
}

uint64_t __aeabi_idivmod(int32_t n, int32_t d)  /* q in r0, r in r1 */
{
    int32_t r;
    int32_t q = idivmod32(n, d, &r);
    return (uint64_t)(uint32_t)q | ((uint64_t)(uint32_t)r << 32);
}
#endif /* HOST_TEST */

/* ------------------------------------------------------------------ */
/* Linux kernel UAPI (identical layout on ARM32 EABI and the x86_64    */
/* host test build; every size/offset asserted below).                 */
/* ------------------------------------------------------------------ */

struct mtd_info_user {
    uint8_t type;
    uint32_t flags;
    uint32_t size;       /* total size of the MTD */
    uint32_t erasesize;
    uint32_t writesize;
    uint32_t oobsize;
    uint64_t padding;
};

struct erase_info_user {
    uint32_t start;
    uint32_t length;
};

struct ubi_attach_req {
    int32_t ubi_num;
    int32_t mtd_num;
    int32_t vid_hdr_offset;
    int16_t max_beb_per1024;
    int8_t disable_fm;
    int8_t need_resv_pool;
    int8_t padding[8];
};

#define UBI_MAX_VOLUME_NAME 127

struct ubi_mkvol_req {
    int32_t vol_id;
    int32_t alignment;
    int64_t bytes;
    int8_t vol_type;
    uint8_t flags;
    int16_t name_len;
    int8_t padding2[4];
    char name[UBI_MAX_VOLUME_NAME + 1];
} __attribute__((packed));

#define MTD_WRITEABLE 0x400u
#define UBI_DYNAMIC_VOLUME 3

#define IOC_NRBITS    8
#define IOC_TYPEBITS  8
#define IOC_SIZEBITS  14
#define IOC_NRSHIFT   0
#define IOC_TYPESHIFT 8
#define IOC_SIZESHIFT 16
#define IOC_DIRSHIFT  30
#define IOC_WRITE     1u
#define IOC_READ      2u
#define IOC(d, t, n, s) \
    ((uint32_t)((uint32_t)(d) << 30 | (uint32_t)(s) << 16 | \
                (uint32_t)(t) << 8 | (uint32_t)(n)))

#define MEMGETINFO     IOC(IOC_READ,  'M', 1,  32)   /* _IOR('M',1,struct mtd_info_user)  */
#define MEMERASE       IOC(IOC_WRITE, 'M', 2,  8)    /* _IOW('M',2,struct erase_info_user) */
#define MEMGETBADBLOCK IOC(IOC_WRITE, 'M', 11, 8)    /* _IOW('M',11,__kernel_loff_t)      */
#define UBI_IOCATT     IOC(IOC_WRITE, 'o', 64, 24)   /* _IOW('o',64,struct ubi_attach_req) */
#define UBI_IOCDET     IOC(IOC_WRITE, 'o', 65, 4)    /* _IOW('o',65,__s32)                */
#define UBI_IOCMKVOL   IOC(IOC_WRITE, 'o', 0,  152)  /* _IOW('o',0,struct ubi_mkvol_req)  */

/* Verified against the 7.2.13-c2a UAPI headers. */
_Static_assert(sizeof(struct mtd_info_user) == 32, "MEMGETINFO struct size (ARM32 ABI)");
_Static_assert(__builtin_offsetof(struct mtd_info_user, padding) == 24, "mtd_info_user.padding offset");
_Static_assert(sizeof(struct erase_info_user) == 8, "MEMERASE struct size");
_Static_assert(sizeof(struct ubi_attach_req) == 24, "UBI_IOCATT struct size");
_Static_assert(__builtin_offsetof(struct ubi_attach_req, disable_fm) == 14, "ubi_attach_req.disable_fm offset");
_Static_assert(__builtin_offsetof(struct ubi_attach_req, need_resv_pool) == 15, "ubi_attach_req.need_resv_pool offset");
_Static_assert(sizeof(struct ubi_mkvol_req) == 152, "UBI_IOCMKVOL packed struct size");
_Static_assert(MEMGETINFO == 0x80204d01u, "MEMGETINFO ioctl number");
_Static_assert(MEMERASE == 0x40084d02u, "MEMERASE ioctl number");
_Static_assert(MEMGETBADBLOCK == 0x40084d0bu, "MEMGETBADBLOCK ioctl number");
_Static_assert(UBI_IOCATT == 0x40186f40u, "UBI_IOCATT ioctl number");
_Static_assert(UBI_IOCDET == 0x40046f41u, "UBI_IOCDET ioctl number");
_Static_assert(UBI_IOCMKVOL == 0x40986f00u, "UBI_IOCMKVOL ioctl number");

/* ------------------------------------------------------------------ */
/* Target constants: V851SE + FORESEE F35SQA001G, 1 GiB SPI-NAND.      */
/* ------------------------------------------------------------------ */

/* file open / seek constants: identical numeric values on Linux ARM32 and
 * x86_64; the HOST_TEST build may already have them from libc headers. */
#ifndef O_RDONLY
#define O_RDONLY 0
#endif
#ifndef O_WRONLY
#define O_WRONLY 1
#endif
#ifndef O_RDWR
#define O_RDWR 2
#endif
#ifndef SEEK_SET
#define SEEK_SET 0
#endif
#ifndef SEEK_CUR
#define SEEK_CUR 1
#endif
#ifndef SEEK_END
#define SEEK_END 2
#endif
#define ERRNO_EINTR 4

#define TARGET_WRITESIZE 2048u
#define TARGET_ERASESIZE 131072u
#define TARGET_OOBSIZE   64u

#define MTD_INDEX_MAX    15u
#define MTD_SCAN_MAX     16u
#define PLANNER_BLOCK_LIMIT 1024u

#define SACRED_MTD_INDEX 2u
#define SACRED_START     0x00400000u
#define SACRED_END       0x00500000u

#define BOOT0_FIXED_BYTES   1048576u
#define UBI_PART_BYTES      95420416u   /* 0x05b00000 */
#define UBI_VID_HDR_OFFSET  2048
#define UBI_LEB_BYTES       126976u     /* erasesize - 2*writesize */
#define UBI_BEB_PER_1024    20u         /* kernel default reserve */
#define UBI_MAX_TOTAL_MIB   86u          /* fits 713 usable 126976-byte LEBs */
#define UBI_ROOTFS_VOL_ID   0
#define UBI_PERSIST_VOL_ID  1

#define EXIT_OK             0
#define EXIT_ERROR           1
#define EXIT_USAGE           2
#define EXIT_REFUSED         3
#define EXIT_VERIFY_FAILED   4

/* ------------------------------------------------------------------ */
/* Syscall wrappers (ARM: svc #0; HOST_TEST: mock or libc).            */
/* ------------------------------------------------------------------ */

static long sys_open(const char *path, long flags)
{
#ifdef HOST_TEST
    extern long host_open_raw(const char *, long, long);
    long fd = mock_open(path, flags, 0);
    if (fd != MOCK_NOT_MINE)
        return fd;
    return host_open_raw(path, flags, 0);
#else
    return syscall3(SYS_OPEN, (long)path, flags, 0);
#endif
}

static long sys_read(long fd, void *buf, long n)
{
#ifdef HOST_TEST
    extern long host_read_raw(long, void *, long);
    long r = mock_read(fd, buf, n);
    return (r != MOCK_NOT_MINE) ? r : host_read_raw(fd, buf, n);
#else
    return syscall3(SYS_READ, fd, (long)buf, n);
#endif
}

static long sys_write(long fd, const void *buf, long n)
{
#ifdef HOST_TEST
    extern long host_write_raw(long, const void *, long);
    long r = mock_write(fd, buf, n);
    return (r != MOCK_NOT_MINE) ? r : host_write_raw(fd, buf, n);
#else
    return syscall3(SYS_WRITE, fd, (long)buf, n);
#endif
}

static long sys_close(long fd)
{
#ifdef HOST_TEST
    extern long host_close_raw(long);
    long r = mock_close(fd);
    return (r != MOCK_NOT_MINE) ? r : host_close_raw(fd);
#else
    return syscall3(SYS_CLOSE, fd, 0, 0);
#endif
}

static long sys_ioctl(long fd, unsigned long req, void *arg)
{
#ifdef HOST_TEST
    return mock_ioctl(fd, req, arg);
#else
    return syscall3(SYS_IOCTL, fd, (long)req, (long)arg);
#endif
}

static long sys_lseek(long fd, long off, long whence)
{
#ifdef HOST_TEST
    extern long host_lseek_raw(long, long, long);
    long r = mock_lseek(fd, off, whence);
    return (r != MOCK_NOT_MINE) ? r : host_lseek_raw(fd, off, whence);
#else
    return syscall3(SYS_LSEEK, fd, off, whence);
#endif
}

/* ------------------------------------------------------------------ */
/* Small helpers.                                                      */
/* ------------------------------------------------------------------ */

static size_t c_strlen(const char *s)
{
    size_t n = 0;
    while (s[n])
        n++;
    return n;
}

static int c_streq(const char *a, const char *b)
{
    size_t i = 0;
    while (a[i] && b[i]) {
        if (a[i] != b[i])
            return 0;
        i++;
    }
    return a[i] == b[i];
}

static int c_starts_with(const char *s, const char *prefix)
{
    size_t i = 0;
    while (prefix[i]) {
        if (s[i] != prefix[i])
            return 0;
        i++;
    }
    return 1;
}

static void trim(char *s)
{
    size_t n = c_strlen(s);
    while (n > 0 && (s[n - 1] == '\n' || s[n - 1] == '\r' ||
                     s[n - 1] == ' ' || s[n - 1] == '\t'))
        s[--n] = 0;
}

static int parse_u32(const char *s, uint32_t *out)
{
    int hex = 0;
    uint32_t val = 0;
    if (s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) {
        hex = 1;
        s += 2;
    }
    if (!*s)
        return -1;
    for (; *s; s++) {
        uint32_t d;
        if (*s >= '0' && *s <= '9')
            d = (uint32_t)(*s - '0');
        else if (hex && *s >= 'a' && *s <= 'f')
            d = (uint32_t)(*s - 'a') + 10;
        else if (hex && *s >= 'A' && *s <= 'F')
            d = (uint32_t)(*s - 'A') + 10;
        else
            return -1;
        if (val > (0xffffffffu - d) / (hex ? 16u : 10u))
            return -1;
        val = val * (hex ? 16u : 10u) + d;
    }
    *out = val;
    return 0;
}

/* lowercase + keep [a-z0-9] only */
static void normalize_label(const char *in, char *out, size_t cap)
{
    size_t p = 0;
    for (size_t i = 0; in[i] && p + 1 < cap; i++) {
        char c = in[i];
        if (c >= 'A' && c <= 'Z')
            c = (char)(c - 'A' + 'a');
        if ((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9'))
            out[p++] = c;
    }
    out[p] = 0;
}

static int is_sacred_name(const char *name)
{
    char norm[64];
    normalize_label(name, norm, sizeof norm);
    if (!norm[0])
        return 0;
    return c_starts_with(norm, "securestorage") ||
           c_starts_with("securestorage", norm);
}

static int parse_mtd_index(const char *dev, uint32_t *idx)
{
    uint32_t v = 0, digits = 0;
    if (!c_starts_with(dev, "/dev/mtd"))
        return -1;
    const char *p = dev + 8;
    while (*p >= '0' && *p <= '9') {
        v = v * 10 + (uint32_t)(*p - '0');
        p++;
        if (++digits > 2)
            return -1;
    }
    if (*p || digits == 0 || v > MTD_INDEX_MAX)
        return -1;
    *idx = v;
    return 0;
}

/* append helpers for small stack buffers */
static size_t ap_str(char *d, size_t p, size_t cap, const char *s)
{
    while (*s && p + 1 < cap)
        d[p++] = *s++;
    d[p] = 0;
    return p;
}

static size_t ap_u32(char *d, size_t p, size_t cap, uint32_t v)
{
    char rev[10];
    uint32_t n = 0;
    do {
        rev[n++] = (char)('0' + v % 10u);
        v /= 10u;
    } while (v && n < sizeof rev);
    while (n > 0 && p + 1 < cap)
        d[p++] = rev[--n];
    d[p] = 0;
    return p;
}

static size_t ap_x32(char *d, size_t p, size_t cap, uint32_t v)
{
    static const char hexd[] = "0123456789abcdef";
    char rev[8];
    uint32_t n = 0;
    do {
        rev[n++] = hexd[v & 15u];
        v >>= 4;
    } while (v && n < sizeof rev);
    while (n > 0 && p + 1 < cap)
        d[p++] = rev[--n];
    d[p] = 0;
    return p;
}

static void mtd_attr_path(char *out, size_t cap, uint32_t n, const char *attr)
{
    size_t p = ap_str(out, 0, cap, "/sys/class/mtd/mtd");
    p = ap_u32(out, p, cap, n);
    ap_str(out, p, cap, attr);
}

static void mtd_dev_path(char *out, size_t cap, uint32_t n)
{
    size_t p = ap_str(out, 0, cap, "/dev/mtd");
    ap_u32(out, p, cap, n);
}

/* ------------------------------------------------------------------ */
/* Output: raw writes, stderr messages, streaming JSON.                */
/* ------------------------------------------------------------------ */

static long write_all(long fd, const void *buf, size_t n)
{
    const uint8_t *b = buf;
    size_t off = 0;
    while (off < n) {
        long w = sys_write(fd, b + off, (long)(n - off));
        if (w == -ERRNO_EINTR)
            continue;
        if (w <= 0)
            return -1;
        off += (size_t)w;
    }
    return 0;
}

static void msg(const char *s)
{
    (void)write_all(2, s, c_strlen(s));
}

static void msg_line2(const char *a, const char *b)
{
    msg(a);
    msg(b);
    msg("\n");
}

static const char usage_text[] =
    "Usage: v851se_mtd_ubi_tool --list-mtd\n"
    "       v851se_mtd_ubi_tool --write-mtd --dev /dev/mtdN --expect-name NAME\n"
    "         --expect-size BYTES --input PATH|- [--mode stream|fixed|preserve]\n"
    "         [--input-offset BYTES] [--input-size BYTES] [--dry-run]\n"
    "       v851se_mtd_ubi_tool --preflight --target DEV NAME SIZE MODE INPUT\n"
    "         [OFFSET SIZE] [--target ...]\n"
    "       v851se_mtd_ubi_tool --ubi-init --dev /dev/mtdN --expect-name ubi\n"
    "         --expect-size 95420416 --rootfs-mib R --persist-mib P [--dry-run]\n"
    "\n"
    "Ironclad guard: /dev/mtd2, any 'secure_storage' label (normalized) and any\n"
    "partition overlapping [0x00400000,0x00500000) are always refused before an\n"
    "O_RDWR open or erase. --expect-name/--expect-size must match the device\n"
    "exactly on every write/erase command.\n"
    "Exit codes: 0 ok, 1 io error, 2 usage, 3 REFUSED, 4 verify mismatch.\n";

struct jbuf {
    long fd;
    char b[512];
    uint32_t len;
};

static void jb_flush(struct jbuf *j)
{
    if (j->len) {
        (void)write_all(j->fd, j->b, j->len);
        j->len = 0;
    }
}

static void jb_ch(struct jbuf *j, char c)
{
    if (j->len + 1 >= sizeof j->b)
        jb_flush(j);
    j->b[j->len++] = c;
}

static void jb_raw(struct jbuf *j, const char *s)
{
    while (*s)
        jb_ch(j, *s++);
}

static void jb_u32(struct jbuf *j, uint32_t v)
{
    char tmp[12];
    ap_u32(tmp, 0, sizeof tmp, v);
    jb_raw(j, tmp);
}

static void jb_str(struct jbuf *j, const char *s)
{
    jb_ch(j, '"');
    for (; *s; s++) {
        char c = *s;
        if (c == '"' || c == '\\') {
            jb_ch(j, '\\');
            jb_ch(j, c);
        } else if ((unsigned char)c >= 32 && (unsigned char)c <= 126) {
            jb_ch(j, c);
        }
    }
    jb_ch(j, '"');
}

static void jb_u32_field(struct jbuf *j, const char *name, uint32_t v)
{
    jb_ch(j, '"');
    jb_raw(j, name);
    jb_raw(j, "\":");
    jb_u32(j, v);
}

static void jb_str_field(struct jbuf *j, const char *name, const char *v)
{
    jb_ch(j, '"');
    jb_raw(j, name);
    jb_raw(j, "\":");
    jb_str(j, v);
}

/* {"status":"...","mode":"...","dev":"...","mtd":N,"reason":"..."} */
static void emit_status(const char *mode, const char *dev, uint32_t mtd,
                        const char *status, const char *reason)
{
    struct jbuf j;
    memset(&j, 0, sizeof j);
    j.fd = 1;
    jb_ch(&j, '{');
    jb_str_field(&j, "status", status);
    if (mode) {
        jb_raw(&j, ",\"");
        jb_raw(&j, "mode");
        jb_raw(&j, "\":");
        jb_str(&j, mode);
    }
    if (dev) {
        jb_raw(&j, ",\"");
        jb_raw(&j, "dev");
        jb_raw(&j, "\":");
        jb_str(&j, dev);
    }
    jb_raw(&j, ",\"");
    jb_raw(&j, "mtd");
    jb_raw(&j, "\":");
    jb_u32(&j, mtd);
    if (reason && reason[0]) {
        jb_raw(&j, ",\"");
        jb_raw(&j, "reason");
        jb_raw(&j, "\":");
        jb_str(&j, reason);
    }
    jb_raw(&j, "}\n");
    jb_flush(&j);
}

/* ------------------------------------------------------------------ */
/* Device I/O helpers.                                                 */
/* ------------------------------------------------------------------ */

static long read_text_file(const char *path, char *out, size_t cap)
{
    size_t total = 0;
    if (cap < 2)
        return -1;
    long fd = sys_open(path, O_RDONLY);
    if (fd < 0)
        return fd;
    while (total + 1 < cap) {
        long r = sys_read(fd, out + total, (long)(cap - 1 - total));
        if (r == -ERRNO_EINTR)
            continue;
        if (r < 0) {
            sys_close(fd);
            return r;
        }
        if (r == 0)
            break;
        total += (size_t)r;
    }
    sys_close(fd);
    out[total] = 0;
    return (long)total;
}

static int read_exact(long fd, uint8_t *buf, uint32_t n)
{
    uint32_t got = 0;
    while (got < n) {
        long r = sys_read(fd, buf + got, (long)(n - got));
        if (r == -ERRNO_EINTR)
            continue;
        if (r <= 0)
            return -1;
        got += (uint32_t)r;
    }
    return 0;
}

static int write_all_fd(long fd, const uint8_t *buf, uint32_t n)
{
    uint32_t done = 0;
    while (done < n) {
        long w = sys_write(fd, buf + done, (long)(n - done));
        if (w == -ERRNO_EINTR)
            continue;
        if (w <= 0)
            return -1;
        done += (uint32_t)w;
    }
    return 0;
}

/* 0 = good block, 1 = bad block, -1 = ioctl error */
static int block_is_bad(long fd, uint32_t block, uint32_t erasesize)
{
    uint64_t off = (uint64_t)block * erasesize;
    long rc = sys_ioctl(fd, MEMGETBADBLOCK, &off);
    if (rc < 0)
        return -1;
    return rc ? 1 : 0;
}

static int erase_block(long fd, uint32_t block, uint32_t erasesize)
{
    struct erase_info_user ei;
    ei.start = block * erasesize;
    ei.length = erasesize;
    return sys_ioctl(fd, MEMERASE, &ei) < 0 ? -1 : 0;
}

/* ------------------------------------------------------------------ */
/* CLI.                                                                */
/* ------------------------------------------------------------------ */

enum { MODE_NONE = 0, MODE_LIST, MODE_WRITE, MODE_UBI_INIT, MODE_HELP };

#define SEEN_DEV     0x01u
#define SEEN_NAME    0x02u
#define SEEN_SIZE    0x04u
#define SEEN_INPUT   0x08u
#define SEEN_MODE    0x10u
#define SEEN_ROOTFS  0x20u
#define SEEN_PERSIST 0x40u
#define SEEN_INPUT_OFFSET 0x80u
#define SEEN_INPUT_SIZE   0x100u

struct cli {
    int mode;
    const char *dev;
    const char *expect_name;
    const char *input;
    const char *write_mode;   /* NULL | "stream" | "fixed" | "preserve" */
    uint32_t expect_size;
    uint32_t rootfs_mib;
    uint32_t persist_mib;
    uint32_t input_offset;
    uint32_t input_size;
    int dry_run;
    int fixed;
    int preserve;
    int input_offset_set;
    int input_size_set;
};

static int parse_cli(int argc, char **argv, struct cli *c)
{
    unsigned seen = 0;
    int i;
    memset(c, 0, sizeof *c);
    for (i = 1; i < argc; i++) {
        const char *a = argv[i];
        const char *val;
        if (c_streq(a, "--help")) {
            if (c->mode)
                return -1;
            c->mode = MODE_HELP;
            continue;
        }
        if (c_streq(a, "--list-mtd")) {
            if (c->mode)
                return -1;
            c->mode = MODE_LIST;
            continue;
        }
        if (c_streq(a, "--write-mtd")) {
            if (c->mode)
                return -1;
            c->mode = MODE_WRITE;
            continue;
        }
        if (c_streq(a, "--ubi-init")) {
            if (c->mode)
                return -1;
            c->mode = MODE_UBI_INIT;
            continue;
        }
        if (c_streq(a, "--dry-run")) {
            if (c->dry_run)
                return -1;
            c->dry_run = 1;
            continue;
        }
        if (i + 1 >= argc)
            return -1;
        val = argv[++i];
        if (c_streq(a, "--dev")) {
            if (seen & SEEN_DEV)
                return -1;
            seen |= SEEN_DEV;
            c->dev = val;
        } else if (c_streq(a, "--expect-name")) {
            if (seen & SEEN_NAME)
                return -1;
            seen |= SEEN_NAME;
            c->expect_name = val;
        } else if (c_streq(a, "--expect-size")) {
            if (seen & SEEN_SIZE)
                return -1;
            seen |= SEEN_SIZE;
            if (parse_u32(val, &c->expect_size))
                return -1;
        } else if (c_streq(a, "--input")) {
            if (seen & SEEN_INPUT)
                return -1;
            seen |= SEEN_INPUT;
            c->input = val;
        } else if (c_streq(a, "--mode")) {
            if (seen & SEEN_MODE)
                return -1;
            seen |= SEEN_MODE;
            c->write_mode = val;
        } else if (c_streq(a, "--input-offset")) {
            if (seen & SEEN_INPUT_OFFSET)
                return -1;
            seen |= SEEN_INPUT_OFFSET;
            if (parse_u32(val, &c->input_offset))
                return -1;
            c->input_offset_set = 1;
        } else if (c_streq(a, "--input-size")) {
            if (seen & SEEN_INPUT_SIZE)
                return -1;
            seen |= SEEN_INPUT_SIZE;
            if (parse_u32(val, &c->input_size))
                return -1;
            c->input_size_set = 1;
        } else if (c_streq(a, "--rootfs-mib")) {
            if (seen & SEEN_ROOTFS)
                return -1;
            seen |= SEEN_ROOTFS;
            if (parse_u32(val, &c->rootfs_mib))
                return -1;
        } else if (c_streq(a, "--persist-mib")) {
            if (seen & SEEN_PERSIST)
                return -1;
            seen |= SEEN_PERSIST;
            if (parse_u32(val, &c->persist_mib))
                return -1;
        } else {
            return -1;
        }
    }
    if (c->mode == MODE_HELP)
        return 0;
    if (c->mode == MODE_LIST) {
        if (seen || c->dry_run)
            return -1;
        return 0;
    }
    if (c->mode == MODE_WRITE) {
        if ((seen & (SEEN_DEV | SEEN_NAME | SEEN_SIZE | SEEN_INPUT)) !=
            (SEEN_DEV | SEEN_NAME | SEEN_SIZE | SEEN_INPUT))
            return -1;
        if (seen & ~(SEEN_DEV | SEEN_NAME | SEEN_SIZE | SEEN_INPUT | SEEN_MODE |
                     SEEN_INPUT_OFFSET | SEEN_INPUT_SIZE))
            return -1;
        if (c->write_mode) {
            if (c_streq(c->write_mode, "fixed"))
                c->fixed = 1;
            else if (c_streq(c->write_mode, "preserve"))
                c->preserve = 1;
            else if (!c_streq(c->write_mode, "stream"))
                return -1;
        }
        if (c->input_offset_set && !c->preserve)
            return -1;
        return 0;
    }
    if (c->mode == MODE_UBI_INIT) {
        if ((seen & (SEEN_DEV | SEEN_NAME | SEEN_SIZE | SEEN_ROOTFS | SEEN_PERSIST)) !=
            (SEEN_DEV | SEEN_NAME | SEEN_SIZE | SEEN_ROOTFS | SEEN_PERSIST))
            return -1;
        if (seen & ~(SEEN_DEV | SEEN_NAME | SEEN_SIZE | SEEN_ROOTFS | SEEN_PERSIST))
            return -1;
        if (c->rootfs_mib == 0 || c->rootfs_mib > 8192u ||
            c->persist_mib == 0 || c->persist_mib > 8192u)
            return -1;
        return 0;
    }
    return -1;
}

/* ------------------------------------------------------------------ */
/* IRONCLAD guard: identity probe + refusal checks.  Runs before any    */
/* O_RDWR open or MEMERASE.  Returns EXIT_OK, EXIT_REFUSED,            */
/* EXIT_ERROR or EXIT_USAGE; fills `reason`.                           */
/* ------------------------------------------------------------------ */

struct target {
    uint32_t index;
    uint32_t size;
    uint32_t erasesize;
    uint32_t writesize;
    uint32_t oobsize;
    uint32_t flags;
    char name[64];
    long ro_fd;
};

static int guard_target(const struct cli *c, int require_ubi_layout,
                        struct target *t, char *reason, size_t rcap)
{
    char path[96];
    char tmp[64];
    long rl;
    uint32_t idx;

    reason[0] = 0;
    memset(t, 0, sizeof *t);

    if (parse_mtd_index(c->dev, &idx) != 0) {
        ap_str(reason, 0, rcap, "--dev must be /dev/mtdN (N in 0..15)");
        return EXIT_USAGE;
    }
    t->index = idx;

    /* Guard 1: the fixed secure_storage partition index. */
    if (idx == SACRED_MTD_INDEX) {
        ap_str(reason, 0, rcap,
               "mtd2 is the sacred secure_storage partition "
               "[0x00400000,0x00500000) and must never be erased or written");
        return EXIT_REFUSED;
    }

    /* Guard 2: sysfs partition label. */
    mtd_attr_path(path, sizeof path, idx, "/name");
    rl = read_text_file(path, t->name, sizeof t->name);
    if (rl <= 0) {
        ap_str(reason, 0, rcap,
               "cannot read ");
        ap_str(reason, c_strlen(reason), rcap, path);
        ap_str(reason, c_strlen(reason), rcap,
               " -- refusing to operate on an unverifiable partition");
        return EXIT_REFUSED;
    }
    trim(t->name);
    if (is_sacred_name(t->name)) {
        ap_str(reason, 0, rcap, "partition label '");
        ap_str(reason, c_strlen(reason), rcap, t->name);
        ap_str(reason, c_strlen(reason), rcap,
               "' refers to secure_storage (sacred factory region)");
        return EXIT_REFUSED;
    }
    if (is_sacred_name(c->expect_name)) {
        ap_str(reason, 0, rcap,
               "--expect-name refers to secure_storage (sacred factory region)");
        return EXIT_REFUSED;
    }

    /* Guard 3: exact identity match. */
    if (!c_streq(t->name, c->expect_name)) {
        ap_str(reason, 0, rcap, "partition name mismatch: device reports '");
        ap_str(reason, c_strlen(reason), rcap, t->name);
        ap_str(reason, c_strlen(reason), rcap, "', --expect-name is '");
        ap_str(reason, c_strlen(reason), rcap, c->expect_name);
        ap_str(reason, c_strlen(reason), rcap, "'");
        return EXIT_REFUSED;
    }

    /* Guard 4: Stage-N1 UBI init requires the exact Stage-N1 mtd5 "ubi" layout.
     * (Yocto images label mtd5 "persist" and use --write-mtd instead.) */
    if (require_ubi_layout) {
        char norm[32];
        normalize_label(c->expect_name, norm, sizeof norm);
        if (!c_streq(norm, "ubi") || c->expect_size != UBI_PART_BYTES) {
            ap_str(reason, 0, rcap,
                   "--ubi-init requires --expect-name ubi and "
                   "--expect-size 95420416 (0x05b00000)");
            return EXIT_REFUSED;
        }
    }

    /* Guard 5: sysfs offset overlap with the sacred region (if exposed). */
    mtd_attr_path(path, sizeof path, idx, "/offset");
    rl = read_text_file(path, tmp, sizeof tmp);
    if (rl > 0) {
        uint32_t off = 0, psize = 0;
        trim(tmp);
        if (parse_u32(tmp, &off) != 0) {
            ap_str(reason, 0, rcap, "cannot parse ");
            ap_str(reason, c_strlen(reason), rcap, path);
            return EXIT_REFUSED;
        }
        mtd_attr_path(path, sizeof path, idx, "/size");
        rl = read_text_file(path, tmp, sizeof tmp);
        trim(tmp);
        if (rl <= 0 || parse_u32(tmp, &psize) != 0) {
            ap_str(reason, 0, rcap, "cannot read/parse ");
            ap_str(reason, c_strlen(reason), rcap, path);
            ap_str(reason, c_strlen(reason), rcap,
                   " -- refusing to operate on an unverifiable partition");
            return EXIT_REFUSED;
        }
        if ((uint64_t)off < SACRED_END &&
            (uint64_t)off + (uint64_t)psize > SACRED_START) {
            ap_str(reason, 0, rcap,
                   "partition range [0x");
            ap_x32(reason, c_strlen(reason), rcap, off);
            ap_str(reason, c_strlen(reason), rcap, ",0x");
            ap_x32(reason, c_strlen(reason), rcap,
                   (uint32_t)((uint64_t)off + psize));
            ap_str(reason, c_strlen(reason), rcap,
                   ") overlaps the sacred secure_storage region "
                   "[0x00400000,0x00500000)");
            return EXIT_REFUSED;
        }
    }

    /* Read-only open + MEMGETINFO are safe; nothing destructive yet. */
    {
        char dev[24];
        mtd_dev_path(dev, sizeof dev, idx);
        long fd = sys_open(dev, O_RDONLY);
        if (fd < 0) {
            ap_str(reason, 0, rcap, "cannot open ");
            ap_str(reason, c_strlen(reason), rcap, dev);
            ap_str(reason, c_strlen(reason), rcap, " read-only");
            return EXIT_ERROR;
        }
        t->ro_fd = fd;
    }
    {
        struct mtd_info_user info;
        memset(&info, 0, sizeof info);
        if (sys_ioctl(t->ro_fd, MEMGETINFO, &info) != 0) {
            ap_str(reason, 0, rcap, "MEMGETINFO failed on /dev/mtd");
            ap_u32(reason, c_strlen(reason), rcap, idx);
            sys_close(t->ro_fd);
            t->ro_fd = -1;
            return EXIT_ERROR;
        }
        t->size = info.size;
        t->erasesize = info.erasesize;
        t->writesize = info.writesize;
        t->oobsize = info.oobsize;
        t->flags = info.flags;
    }

    /* Guard 6: geometry must be F35SQA001G. */
    if (t->writesize != TARGET_WRITESIZE || t->erasesize != TARGET_ERASESIZE) {
        ap_str(reason, 0, rcap, "unexpected geometry: writesize=");
        ap_u32(reason, c_strlen(reason), rcap, t->writesize);
        ap_str(reason, c_strlen(reason), rcap, " erasesize=");
        ap_u32(reason, c_strlen(reason), rcap, t->erasesize);
        ap_str(reason, c_strlen(reason), rcap,
               " (F35SQA001G requires 2048/131072)");
        sys_close(t->ro_fd);
        t->ro_fd = -1;
        return EXIT_REFUSED;
    }

    /* Guard 7: kernel must agree the partition is writable. */
    if (!(t->flags & MTD_WRITEABLE)) {
        ap_str(reason, 0, rcap,
               "kernel reports /dev/mtd");
        ap_u32(reason, c_strlen(reason), rcap, idx);
        ap_str(reason, c_strlen(reason), rcap,
               " as non-writeable (MTD_WRITEABLE unset)");
        sys_close(t->ro_fd);
        t->ro_fd = -1;
        return EXIT_REFUSED;
    }

    /* Guard 8: exact size match. */
    if (t->size != c->expect_size) {
        ap_str(reason, 0, rcap, "partition size mismatch: device reports ");
        ap_u32(reason, c_strlen(reason), rcap, t->size);
        ap_str(reason, c_strlen(reason), rcap, " bytes, --expect-size is ");
        ap_u32(reason, c_strlen(reason), rcap, c->expect_size);
        sys_close(t->ro_fd);
        t->ro_fd = -1;
        return EXIT_REFUSED;
    }

    return EXIT_OK;
}

static int report_guard(const char *mode, const struct cli *c, int grc,
                        const char *reason)
{
    uint32_t idx = 0;
    if (c->dev)
        (void)parse_mtd_index(c->dev, &idx);
    if (grc == EXIT_REFUSED) {
        emit_status(mode, c->dev, idx, "refused", reason);
        msg_line2("REFUSED: ", reason);
    } else {
        emit_status(mode, c->dev, idx, "error", reason);
        msg_line2("ERROR: ", reason);
    }
    return grc;
}

/* ------------------------------------------------------------------ */
/* --list-mtd (read-only).                                            */
/* ------------------------------------------------------------------ */

static int cmd_list(void)
{
    struct jbuf j;
    int first = 1;

    memset(&j, 0, sizeof j);
    j.fd = 1;
    jb_raw(&j, "{\"mtds\":[\n");

    for (uint32_t n = 0; n < MTD_SCAN_MAX; n++) {
        char name[64];
        char path[96];
        char dev[24];
        char offbuf[32];
        struct mtd_info_user info;
        long fd;
        int have_info = 0;
        int can_scan = 0;
        int have_offset = 0;
        uint32_t offset_val = 0;

        mtd_attr_path(path, sizeof path, n, "/name");
        if (read_text_file(path, name, sizeof name) <= 0)
            continue;
        trim(name);

        mtd_attr_path(path, sizeof path, n, "/offset");
        if (read_text_file(path, offbuf, sizeof offbuf) > 0) {
            trim(offbuf);
            if (parse_u32(offbuf, &offset_val) == 0)
                have_offset = 1;
        }

        mtd_dev_path(dev, sizeof dev, n);
        fd = sys_open(dev, O_RDONLY);
        if (fd >= 0) {
            memset(&info, 0, sizeof info);
            if (sys_ioctl(fd, MEMGETINFO, &info) == 0) {
                have_info = 1;
                can_scan = 1;
            }
        }
        if (!have_info) {
            /* fall back to sysfs geometry */
            uint32_t sz, es, ws, os_;
            char v[32];
            mtd_attr_path(path, sizeof path, n, "/size");
            if (read_text_file(path, v, sizeof v) <= 0)
                continue;
            trim(v);
            if (parse_u32(v, &sz))
                continue;
            mtd_attr_path(path, sizeof path, n, "/erasesize");
            if (read_text_file(path, v, sizeof v) <= 0)
                continue;
            trim(v);
            if (parse_u32(v, &es))
                continue;
            mtd_attr_path(path, sizeof path, n, "/writesize");
            if (read_text_file(path, v, sizeof v) <= 0)
                continue;
            trim(v);
            if (parse_u32(v, &ws))
                continue;
            mtd_attr_path(path, sizeof path, n, "/oobsize");
            if (read_text_file(path, v, sizeof v) <= 0)
                continue;
            trim(v);
            if (parse_u32(v, &os_))
                continue;
            memset(&info, 0, sizeof info);
            info.size = sz;
            info.erasesize = es;
            info.writesize = ws;
            info.oobsize = os_;
        }

        if (!first)
            jb_raw(&j, ",\n");
        first = 0;

        jb_ch(&j, '{');
        jb_u32_field(&j, "index", n);
        jb_raw(&j, ",");
        jb_str_field(&j, "name", name);
        jb_raw(&j, ",");
        jb_u32_field(&j, "size", info.size);
        jb_raw(&j, ",");
        jb_u32_field(&j, "erasesize", info.erasesize);
        jb_raw(&j, ",");
        jb_u32_field(&j, "writesize", info.writesize);
        jb_raw(&j, ",");
        jb_u32_field(&j, "oobsize", info.oobsize);
        jb_raw(&j, ",");
        if (have_offset) {
            jb_u32_field(&j, "offset", offset_val);
            jb_raw(&j, ",");
        }
        jb_raw(&j, "\"bad_blocks\":[");

        if (can_scan && info.erasesize) {
            uint32_t blocks = 0;
            int bf = 1;
            /* addition only (no division) so the loop is portable */
            while (blocks < PLANNER_BLOCK_LIMIT) {
                uint64_t pos = (uint64_t)blocks * info.erasesize;
                if (pos >= info.size)
                    break;
                if (block_is_bad(fd, blocks, info.erasesize) == 1) {
                    if (!bf)
                        jb_ch(&j, ',');
                    bf = 0;
                    jb_u32(&j, blocks);
                }
                blocks++;
            }
        }
        if (fd >= 0)
            sys_close(fd);
        jb_raw(&j, "]}");
    }
    jb_raw(&j, "\n]}\n");
    jb_flush(&j);
    return EXIT_OK;
}

/* ------------------------------------------------------------------ */
/* --write-mtd (stream | fixed | preserve) and --preflight.            */
/* ------------------------------------------------------------------ */

static uint32_t s_chunk_block[PLANNER_BLOCK_LIMIT];
static uint8_t s_chunk_skip[PLANNER_BLOCK_LIMIT];
static uint8_t s_block_bad[PLANNER_BLOCK_LIMIT];
static uint8_t s_block_written[PLANNER_BLOCK_LIMIT];
static uint8_t s_chunk_buf[131072];
static uint8_t s_page_buf[2048];

static void close_input_fd(long fd)
{
    if (fd > 0)
        sys_close(fd);
}

/* Validate every guard, input, geometry and capacity rule for one target
 * without opening the MTD read-write or erasing anything.  On success
 * returns EXIT_OK with in_fd and t->ro_fd open; caller closes both. */
static int validate_write_target(const struct cli *c, struct target *t,
                                 long *in_fd_out, uint32_t *input_size_out,
                                 uint32_t *part_blocks_out, uint32_t *chunks_out,
                                 uint32_t *bad_skipped_out,
                                 uint32_t *trailing_blocks_out,
                                 char *reason, size_t rcap)
{
    long in_fd = -1;
    long sz;
    uint32_t input_size, part_blocks, chunks, k, next_good = 0;
    uint32_t bad_skipped = 0, trailing = 0;
    int grc, rc = EXIT_ERROR;

    reason[0] = 0;
    grc = guard_target(c, 0, t, reason, rcap);
    if (grc != EXIT_OK)
        return grc;

    {
        int input_stdin = c_streq(c->input, "-");
        if (input_stdin) {
            if (!c->input_size_set || c->input_size == 0) {
                ap_str(reason, 0, rcap,
                       "--input - requires explicit --input-size BYTES");
                goto fail;
            }
            in_fd = 0;
            input_size = c->input_size;
        } else {
            in_fd = sys_open(c->input, O_RDONLY);
            if (in_fd < 0) {
                ap_str(reason, 0, rcap, "cannot open --input ");
                ap_str(reason, c_strlen(reason), rcap, c->input);
                goto fail;
            }
            sz = sys_lseek(in_fd, 0, SEEK_END);
            if (sz <= 0 || (uint64_t)sz > 0xffffffffull ||
                sys_lseek(in_fd, 0, SEEK_SET) != 0) {
                ap_str(reason, 0, rcap,
                       "cannot determine --input size (or input is empty)");
                goto fail;
            }
            if (c->input_size_set && (uint32_t)sz != c->input_size) {
                ap_str(reason, 0, rcap,
                       "--input-size does not match --input file size");
                goto fail;
            }
            input_size = c->input_size_set ? c->input_size : (uint32_t)sz;
        }
    }

    part_blocks = 0;
    while (part_blocks < PLANNER_BLOCK_LIMIT) {
        uint64_t pos = (uint64_t)part_blocks * t->erasesize;
        if (pos >= t->size)
            break;
        part_blocks++;
    }
    if (part_blocks == 0) {
        ap_str(reason, 0, rcap, "partition has no erase blocks");
        goto fail;
    }
    if (c->fixed && input_size != BOOT0_FIXED_BYTES) {
        ap_str(reason, 0, rcap,
               "fixed mode requires a packed 1 MiB (1048576-byte) boot0 image, got ");
        ap_u32(reason, c_strlen(reason), rcap, input_size);
        goto fail;
    }
    if (c->preserve) {
        if (!c->input_offset_set && !c->input_size_set &&
            input_size != t->size) {
            ap_str(reason, 0, rcap,
                   "preserve mode requires a full-partition image matching partition size ");
            ap_u32(reason, c_strlen(reason), rcap, t->size);
            ap_str(reason, c_strlen(reason), rcap, " bytes, got ");
            ap_u32(reason, c_strlen(reason), rcap, input_size);
            ap_str(reason, c_strlen(reason), rcap,
                   " (or explicit --input-offset/--input-size slice)");
            goto fail;
        }
        if ((c->input_offset % t->erasesize) != 0 ||
            (input_size % t->erasesize) != 0 || input_size == 0) {
            ap_str(reason, 0, rcap,
                   "preserve slice requires --input-offset and --input-size aligned to erase block size ");
            ap_u32(reason, c_strlen(reason), rcap, t->erasesize);
            goto fail;
        }
        if ((uint64_t)c->input_offset > (uint64_t)t->size ||
            (uint64_t)input_size >
                (uint64_t)t->size - (uint64_t)c->input_offset) {
            ap_str(reason, 0, rcap,
                   "preserve slice exceeds partition: offset=");
            ap_u32(reason, c_strlen(reason), rcap, c->input_offset);
            ap_str(reason, c_strlen(reason), rcap, " size=");
            ap_u32(reason, c_strlen(reason), rcap, input_size);
            ap_str(reason, c_strlen(reason), rcap, " partition=");
            ap_u32(reason, c_strlen(reason), rcap, t->size);
            goto fail;
        }
    } else if ((uint64_t)input_size > (uint64_t)t->size) {
        ap_str(reason, 0, rcap, "input (");
        ap_u32(reason, c_strlen(reason), rcap, input_size);
        ap_str(reason, c_strlen(reason), rcap,
               " bytes) is larger than the partition (");
        ap_u32(reason, c_strlen(reason), rcap, t->size);
        ap_str(reason, c_strlen(reason), rcap, " bytes)");
        goto fail;
    }

    chunks = 0;
    while ((uint64_t)chunks * t->erasesize < input_size)
        chunks++;
    if (chunks > part_blocks) {
        ap_str(reason, 0, rcap,
               "input needs more erase blocks than the partition has");
        goto fail;
    }

    /* Full bad-block scan with the read-only fd (still nothing erased). */
    for (k = 0; k < part_blocks; k++) {
        int bad = block_is_bad(t->ro_fd, k, t->erasesize);
        if (bad < 0) {
            ap_str(reason, 0, rcap, "MEMGETBADBLOCK failed on block ");
            ap_u32(reason, c_strlen(reason), rcap, k);
            goto fail;
        }
        s_block_bad[k] = (uint8_t)bad;
        s_block_written[k] = 0;
        if (bad)
            bad_skipped++;
    }

    for (k = 0; k < chunks; k++)
        s_chunk_skip[k] = 0;

    if (c->fixed || c->preserve) {
        /* identity block mapping: chunk k -> physical block base+k, no shift.
         * A slice offset only selects the starting physical block; bytes
         * belonging to a bad block inside the slice are consumed and skipped. */
        uint32_t base_block = c->preserve ?
            (c->input_offset / t->erasesize) : 0;
        for (k = 0; k < chunks; k++) {
            uint32_t block = base_block + k;
            if (block >= part_blocks) {
                ap_str(reason, 0, rcap,
                       "preserve slice exceeds partition blocks");
                goto fail;
            }
            if (s_block_bad[block]) {
                s_chunk_skip[k] = 1;
                continue;
            }
            s_chunk_block[k] = block;
            s_block_written[block] = 1;
        }
    } else {
        /* stream: pack chunks into successive good blocks, then erase every
         * remaining good block in the partition (stale UBI/PEB tail). */
        for (k = 0; k < chunks; k++) {
            while (next_good < part_blocks && s_block_bad[next_good])
                next_good++;
            if (next_good == part_blocks) {
                ap_str(reason, 0, rcap,
                       "not enough good blocks in partition for input");
                goto fail;
            }
            s_chunk_block[k] = next_good;
            s_block_written[next_good] = 1;
            next_good++;
        }
        for (k = 0; k < part_blocks; k++)
            if (!s_block_bad[k] && !s_block_written[k])
                trailing++;
    }

    *in_fd_out = in_fd;
    *input_size_out = input_size;
    *part_blocks_out = part_blocks;
    *chunks_out = chunks;
    *bad_skipped_out = bad_skipped;
    *trailing_blocks_out = trailing;
    return EXIT_OK;

fail:
    close_input_fd(in_fd);
    if (t->ro_fd >= 0)
        sys_close(t->ro_fd);
    t->ro_fd = -1;
    return rc;
}

static int cmd_write_mtd(const struct cli *c)
{
    struct target t;
    char reason[224];
    long in_fd = -1, rw_fd = -1;
    uint32_t input_size, part_blocks, chunks, bad_skipped = 0;
    uint32_t trailing_blocks = 0, trailing_erased = 0;
    uint32_t k, blocks_written = 0;
    uint64_t bytes_written = 0;
    int grc;

    grc = validate_write_target(c, &t, &in_fd, &input_size, &part_blocks,
                                &chunks, &bad_skipped, &trailing_blocks,
                                reason, sizeof reason);
    if (grc != EXIT_OK)
        return report_guard("write-mtd", c, grc, reason);

    if (c->dry_run) {
        struct jbuf j;
        uint64_t planned = 0;
        uint32_t planned_blocks = 0;
        for (k = 0; k < chunks; k++) {
            uint32_t clen = input_size - k * t.erasesize;
            uint32_t extent;
            if (clen > t.erasesize)
                clen = t.erasesize;
            extent = (clen + t.writesize - 1) & ~(t.writesize - 1);
            if (!s_chunk_skip[k]) {
                planned += extent;
                planned_blocks++;
            }
        }
        memset(&j, 0, sizeof j);
        j.fd = 1;
        jb_ch(&j, '{');
        jb_str_field(&j, "status", "ok");
        jb_raw(&j, ",");
        jb_str_field(&j, "mode", "write-mtd");
        jb_raw(&j, ",");
        jb_str_field(&j, "dev", c->dev);
        jb_raw(&j, ",");
        jb_u32_field(&j, "mtd", t.index);
        jb_raw(&j, ",");
        jb_str_field(&j, "name", t.name);
        jb_raw(&j, ",");
        jb_u32_field(&j, "size", t.size);
        jb_raw(&j, ",");
        jb_str_field(&j, "input", c->input);
        jb_raw(&j, ",");
        jb_u32_field(&j, "input_size", input_size);
        jb_raw(&j, ",");
        jb_u32_field(&j, "input_offset", c->preserve ? c->input_offset : 0);
        jb_raw(&j, ",");
        jb_str_field(&j, "write_mode",
                     c->fixed ? "fixed" : (c->preserve ? "preserve" : "stream"));
        jb_raw(&j, ",");
        jb_raw(&j, "\"dry_run\":true,");
        jb_u32_field(&j, "chunk_blocks", chunks);
        jb_raw(&j, ",");
        jb_u32_field(&j, "blocks_planned", planned_blocks);
        jb_raw(&j, ",");
        jb_u32_field(&j, "bad_skipped", bad_skipped);
        jb_raw(&j, ",");
        jb_u32_field(&j, "trailing_erase_blocks", trailing_blocks);
        jb_raw(&j, ",");
        jb_raw(&j, "\"bytes_planned\":");
        {
            char tmp[24];
            ap_u32(tmp, 0, sizeof tmp, (uint32_t)planned);
            jb_raw(&j, tmp);
        }
        jb_raw(&j, "}\n");
        jb_flush(&j);
        close_input_fd(in_fd);
        sys_close(t.ro_fd);
        return EXIT_OK;
    }

    /* All guards passed: only NOW open for read-write. */
    rw_fd = sys_open(c->dev, O_RDWR);
    if (rw_fd < 0) {
        ap_str(reason, 0, sizeof reason, "cannot open ");
        ap_str(reason, c_strlen(reason), sizeof reason, c->dev);
        ap_str(reason, c_strlen(reason), sizeof reason, " read-write");
        close_input_fd(in_fd);
        sys_close(t.ro_fd);
        return report_guard("write-mtd", c, EXIT_ERROR, reason);
    }

    for (k = 0; k < chunks; k++) {
        uint32_t block, clen, extent, off;
        clen = input_size - k * t.erasesize;
        if (clen > t.erasesize)
            clen = t.erasesize;

        /* Consume the input stream in order, including the bytes carried by
         * a skipped bad block, so stdin/slice restore needs no seeking. */
        if (read_exact(in_fd, s_chunk_buf, clen) != 0) {
            sys_close(rw_fd);
            close_input_fd(in_fd);
            sys_close(t.ro_fd);
            return report_guard("write-mtd", c, EXIT_ERROR,
                                "short read from --input");
        }
        if (s_chunk_skip[k])
            continue;

        block = s_chunk_block[k];
        extent = (clen + t.writesize - 1) & ~(t.writesize - 1);
        memset(s_chunk_buf + clen, 0xFF, extent - clen);

        if (block_is_bad(rw_fd, block, t.erasesize) != 0) {
            ap_str(reason, 0, sizeof reason,
                   "planned block turned bad before erase (block ");
            ap_u32(reason, c_strlen(reason), sizeof reason, block);
            ap_str(reason, c_strlen(reason), sizeof reason, ")");
            sys_close(rw_fd);
            close_input_fd(in_fd);
            sys_close(t.ro_fd);
            return report_guard("write-mtd", c, EXIT_ERROR, reason);
        }
        if (erase_block(rw_fd, block, t.erasesize) != 0) {
            ap_str(reason, 0, sizeof reason, "MEMERASE failed on block ");
            ap_u32(reason, c_strlen(reason), sizeof reason, block);
            sys_close(rw_fd);
            close_input_fd(in_fd);
            sys_close(t.ro_fd);
            return report_guard("write-mtd", c, EXIT_ERROR, reason);
        }
        if (sys_lseek(rw_fd, (long)((uint64_t)block * t.erasesize), SEEK_SET) < 0) {
            sys_close(rw_fd);
            close_input_fd(in_fd);
            sys_close(t.ro_fd);
            return report_guard("write-mtd", c, EXIT_ERROR,
                                "lseek on flash device failed");
        }
        for (off = 0; off < extent; off += t.writesize) {
            if (write_all_fd(rw_fd, s_chunk_buf + off, t.writesize) != 0) {
                ap_str(reason, 0, sizeof reason, "flash write failed on block ");
                ap_u32(reason, c_strlen(reason), sizeof reason, block);
                sys_close(rw_fd);
                close_input_fd(in_fd);
                sys_close(t.ro_fd);
                return report_guard("write-mtd", c, EXIT_ERROR, reason);
            }
        }

        /* Read back every written good block now, while this exact chunk is
         * still available in the 128 KiB buffer (streaming input support). */
        if (sys_lseek(rw_fd, (long)((uint64_t)block * t.erasesize), SEEK_SET) < 0) {
            sys_close(rw_fd);
            close_input_fd(in_fd);
            sys_close(t.ro_fd);
            return report_guard("write-mtd", c, EXIT_ERROR,
                                "lseek on flash device failed");
        }
        for (off = 0; off < extent; off += t.writesize) {
            if (read_exact(rw_fd, s_page_buf, t.writesize) != 0) {
                ap_str(reason, 0, sizeof reason, "read-back failed on block ");
                ap_u32(reason, c_strlen(reason), sizeof reason, block);
                sys_close(rw_fd);
                close_input_fd(in_fd);
                sys_close(t.ro_fd);
                return report_guard("write-mtd", c, EXIT_ERROR, reason);
            }
            if (memcmp(s_page_buf, s_chunk_buf + off, t.writesize) != 0) {
                ap_str(reason, 0, sizeof reason,
                       "read-back mismatch on block ");
                ap_u32(reason, c_strlen(reason), sizeof reason, block);
                ap_str(reason, c_strlen(reason), sizeof reason,
                       " at page offset ");
                ap_u32(reason, c_strlen(reason), sizeof reason, off);
                emit_status("write-mtd", c->dev, t.index, "verify_failed",
                            reason);
                msg_line2("VERIFY FAILED: ", reason);
                sys_close(rw_fd);
                close_input_fd(in_fd);
                sys_close(t.ro_fd);
                return EXIT_VERIFY_FAILED;
            }
        }
        bytes_written += extent;
        blocks_written++;
    }

    /* stream mode: erase every remaining good block in the partition so
     * stale Stage-N1 UBI PEBs after the new image cannot confuse attach. */
    if (!c->fixed && !c->preserve) {
        for (k = 0; k < part_blocks; k++) {
            if (s_block_written[k] || s_block_bad[k])
                continue;
            if (block_is_bad(rw_fd, k, t.erasesize) != 0) {
                ap_str(reason, 0, sizeof reason,
                       "trailing block turned bad before erase (block ");
                ap_u32(reason, c_strlen(reason), sizeof reason, k);
                ap_str(reason, c_strlen(reason), sizeof reason, ")");
                sys_close(rw_fd);
                close_input_fd(in_fd);
                sys_close(t.ro_fd);
                return report_guard("write-mtd", c, EXIT_ERROR, reason);
            }
            if (erase_block(rw_fd, k, t.erasesize) != 0) {
                ap_str(reason, 0, sizeof reason,
                       "MEMERASE failed on trailing block ");
                ap_u32(reason, c_strlen(reason), sizeof reason, k);
                sys_close(rw_fd);
                close_input_fd(in_fd);
                sys_close(t.ro_fd);
                return report_guard("write-mtd", c, EXIT_ERROR, reason);
            }
            trailing_erased++;
        }
    }

    sys_close(rw_fd);
    close_input_fd(in_fd);
    sys_close(t.ro_fd);

    {
        struct jbuf j;
        memset(&j, 0, sizeof j);
        j.fd = 1;
        jb_ch(&j, '{');
        jb_str_field(&j, "status", "ok");
        jb_raw(&j, ",");
        jb_str_field(&j, "mode", "write-mtd");
        jb_raw(&j, ",");
        jb_str_field(&j, "dev", c->dev);
        jb_raw(&j, ",");
        jb_u32_field(&j, "mtd", t.index);
        jb_raw(&j, ",");
        jb_str_field(&j, "name", t.name);
        jb_raw(&j, ",");
        jb_u32_field(&j, "size", t.size);
        jb_raw(&j, ",");
        jb_str_field(&j, "input", c->input);
        jb_raw(&j, ",");
        jb_u32_field(&j, "input_size", input_size);
        jb_raw(&j, ",");
        jb_u32_field(&j, "input_offset", c->preserve ? c->input_offset : 0);
        jb_raw(&j, ",");
        jb_str_field(&j, "write_mode",
                     c->fixed ? "fixed" : (c->preserve ? "preserve" : "stream"));
        jb_raw(&j, ",\"dry_run\":false,");
        jb_u32_field(&j, "chunk_blocks", chunks);
        jb_raw(&j, ",");
        jb_u32_field(&j, "blocks_written", blocks_written);
        jb_raw(&j, ",");
        jb_u32_field(&j, "bad_skipped", bad_skipped);
        jb_raw(&j, ",");
        jb_u32_field(&j, "trailing_erased", trailing_erased);
        jb_raw(&j, ",\"bytes_written\":");
        {
            char tmp[24];
            ap_u32(tmp, 0, sizeof tmp, (uint32_t)bytes_written);
            jb_raw(&j, tmp);
        }
        jb_raw(&j, ",");
        jb_str_field(&j, "verify", "ok");
        jb_raw(&j, "}\n");
        jb_flush(&j);
    }
    return EXIT_OK;
}

/* Preflight every target (all read-only) before a plan's first write. */
#define PREFLIGHT_MAX_TARGETS 16
static int cmd_preflight(int argc, char **argv)
{
    struct pf_result {
        const char *dev;
        char name[64];
        uint32_t size;
        const char *input;
        const char *mode;
        uint32_t input_size, input_offset, chunks, bad_skipped, trailing_blocks;
    } results[PREFLIGHT_MAX_TARGETS];
    int count = 0, i = 2;
    char reason[224];

    while (i < argc) {
        struct cli c;
        struct target t;
        uint32_t input_size = 0, part_blocks = 0, chunks = 0;
        uint32_t bad_skipped = 0, trailing_blocks = 0;
        long in_fd = -1;
        int grc;

        if (!c_streq(argv[i], "--target") || i + 5 >= argc)
            return EXIT_USAGE;
        if (count >= PREFLIGHT_MAX_TARGETS)
            return EXIT_USAGE;
        memset(&c, 0, sizeof c);
        c.mode = MODE_WRITE;
        c.dev = argv[i + 1];
        c.expect_name = argv[i + 2];
        if (parse_u32(argv[i + 3], &c.expect_size))
            return EXIT_USAGE;
        c.write_mode = argv[i + 4];
        if (c_streq(c.write_mode, "fixed"))
            c.fixed = 1;
        else if (c_streq(c.write_mode, "preserve"))
            c.preserve = 1;
        else if (!c_streq(c.write_mode, "stream"))
            return EXIT_USAGE;
        c.input = argv[i + 5];
        i += 6;
        if (i < argc && !c_streq(argv[i], "--target")) {
            if (i + 1 >= argc ||
                parse_u32(argv[i], &c.input_offset) ||
                parse_u32(argv[i + 1], &c.input_size))
                return EXIT_USAGE;
            c.input_offset_set = 1;
            c.input_size_set = 1;
            i += 2;
            if (i < argc && !c_streq(argv[i], "--target"))
                return EXIT_USAGE;
        }
        if (c.input_offset_set && !c.preserve)
            return EXIT_USAGE;

        grc = validate_write_target(&c, &t, &in_fd, &input_size, &part_blocks,
                                    &chunks, &bad_skipped, &trailing_blocks,
                                    reason, sizeof reason);
        (void)part_blocks;
        if (grc != EXIT_OK)
            return report_guard("preflight", &c, grc, reason);
        close_input_fd(in_fd);
        sys_close(t.ro_fd);

        results[count].dev = c.dev;
        {
            size_t n = c_strlen(t.name);
            if (n >= sizeof results[count].name)
                n = sizeof results[count].name - 1;
            memcpy(results[count].name, t.name, n);
            results[count].name[n] = 0;
        }
        results[count].size = t.size;
        results[count].input = c.input;
        results[count].mode = c.write_mode;
        results[count].input_size = input_size;
        results[count].input_offset = c.preserve ? c.input_offset : 0;
        results[count].chunks = chunks;
        results[count].bad_skipped = bad_skipped;
        results[count].trailing_blocks = trailing_blocks;
        count++;
    }
    if (count == 0)
        return EXIT_USAGE;

    {
        struct jbuf j;
        memset(&j, 0, sizeof j);
        j.fd = 1;
        jb_ch(&j, '{');
        jb_str_field(&j, "status", "ok");
        jb_raw(&j, ",");
        jb_str_field(&j, "mode", "preflight");
        jb_raw(&j, ",\"targets\":[");
        for (i = 0; i < count; i++) {
            if (i > 0)
                jb_ch(&j, ',');
            jb_ch(&j, '{');
            jb_str_field(&j, "dev", results[i].dev);
            jb_raw(&j, ",");
            jb_str_field(&j, "name", results[i].name);
            jb_raw(&j, ",");
            jb_u32_field(&j, "size", results[i].size);
            jb_raw(&j, ",");
            jb_str_field(&j, "input", results[i].input);
            jb_raw(&j, ",");
            jb_u32_field(&j, "input_size", results[i].input_size);
            jb_raw(&j, ",");
            jb_u32_field(&j, "input_offset", results[i].input_offset);
            jb_raw(&j, ",");
            jb_str_field(&j, "write_mode", results[i].mode);
            jb_raw(&j, ",");
            jb_u32_field(&j, "chunk_blocks", results[i].chunks);
            jb_raw(&j, ",");
            jb_u32_field(&j, "bad_skipped", results[i].bad_skipped);
            jb_raw(&j, ",");
            jb_u32_field(&j, "trailing_erase_blocks", results[i].trailing_blocks);
            jb_raw(&j, "}");
        }
        jb_raw(&j, "]}\n");
        jb_flush(&j);
    }
    return EXIT_OK;
}

/* ------------------------------------------------------------------ */
/* --ubi-init.                                                         */
/* ------------------------------------------------------------------ */

static int ubi_mkvol(long fd, int vol_id, const char *name, uint32_t mib)
{
    struct ubi_mkvol_req r;
    size_t i;
    memset(&r, 0, sizeof r);
    r.vol_id = vol_id;
    r.alignment = 1;
    r.bytes = (int64_t)mib * 1048576;
    r.vol_type = UBI_DYNAMIC_VOLUME;
    r.flags = 0;
    r.name_len = (int16_t)c_strlen(name);
    for (i = 0; i < sizeof r.name; i++)
        r.name[i] = (i < (size_t)r.name_len) ? name[i] : 0;
    return sys_ioctl(fd, UBI_IOCMKVOL, &r) < 0 ? -1 : 0;
}

static int cmd_ubi_init(const struct cli *c)
{
    struct target t;
    char reason[224];
    char dev[24];
    long rw_fd = -1, ctrl_fd = -1, ubi_fd = -1;
    uint32_t leb, pebs, overhead, bad_count = 0, erased = 0, usable, b;
    uint64_t vol_bytes, usable_bytes;
    int grc, ubi_num = -1;

    grc = guard_target(c, 1, &t, reason, sizeof reason);
    if (grc != EXIT_OK)
        return report_guard("ubi-init", c, grc, reason);

    leb = t.erasesize - 2 * t.writesize;              /* 126976 */
    pebs = 0;
    while ((uint64_t)pebs * t.erasesize < t.size)
        pebs++;                                       /* 728 */
    overhead = 1 + pebs * UBI_BEB_PER_1024 / 1024;    /* 15 */

    if ((uint64_t)(c->rootfs_mib + c->persist_mib) * 1048576u >
        (uint64_t)UBI_MAX_TOTAL_MIB * 1048576u) {
        ap_str(reason, 0, sizeof reason,
               "rootfs+persist exceeds the 86 MiB policy for 713 usable "
               "126976-byte LEBs (got ");
        ap_u32(reason, c_strlen(reason), sizeof reason,
               c->rootfs_mib + c->persist_mib);
        ap_str(reason, c_strlen(reason), sizeof reason, " MiB)");
        sys_close(t.ro_fd);
        return report_guard("ubi-init", c, EXIT_REFUSED, reason);
    }

    if (pebs > PLANNER_BLOCK_LIMIT) {
        sys_close(t.ro_fd);
        return report_guard("ubi-init", c, EXIT_ERROR,
                            "partition too large for the planner");
    }

    for (b = 0; b < pebs; b++) {
        int bad = block_is_bad(t.ro_fd, b, t.erasesize);
        if (bad < 0) {
            ap_str(reason, 0, sizeof reason,
                   "MEMGETBADBLOCK failed on block ");
            ap_u32(reason, c_strlen(reason), sizeof reason, b);
            sys_close(t.ro_fd);
            return report_guard("ubi-init", c, EXIT_ERROR, reason);
        }
        s_block_bad[b] = (uint8_t)bad;
        if (bad)
            bad_count++;
    }
    usable = pebs - overhead - bad_count;
    usable_bytes = (uint64_t)usable * leb;
    vol_bytes = (uint64_t)(c->rootfs_mib + c->persist_mib) * 1048576u;
    if (vol_bytes > usable_bytes) {
        ap_str(reason, 0, sizeof reason,
               "rootfs+persist (");
        ap_u32(reason, c_strlen(reason), sizeof reason,
               c->rootfs_mib + c->persist_mib);
        ap_str(reason, c_strlen(reason), sizeof reason,
               " MiB) exceeds usable capacity of ");
        ap_u32(reason, c_strlen(reason), sizeof reason, usable);
        ap_str(reason, c_strlen(reason), sizeof reason, " LEBs");
        sys_close(t.ro_fd);
        return report_guard("ubi-init", c, EXIT_REFUSED, reason);
    }

    if (c->dry_run) {
        struct jbuf j;
        memset(&j, 0, sizeof j);
        j.fd = 1;
        jb_ch(&j, '{');
        jb_str_field(&j, "status", "ok");
        jb_raw(&j, ",");
        jb_str_field(&j, "mode", "ubi-init");
        jb_raw(&j, ",");
        jb_str_field(&j, "dev", c->dev);
        jb_raw(&j, ",");
        jb_u32_field(&j, "mtd", t.index);
        jb_raw(&j, ",");
        jb_str_field(&j, "name", t.name);
        jb_raw(&j, ",");
        jb_u32_field(&j, "size", t.size);
        jb_raw(&j, ",\"dry_run\":true,");
        jb_u32_field(&j, "pebs_total", pebs);
        jb_raw(&j, ",");
        jb_u32_field(&j, "pebs_bad", bad_count);
        jb_raw(&j, ",");
        jb_u32_field(&j, "pebs_to_erase", pebs - bad_count);
        jb_raw(&j, ",");
        jb_u32_field(&j, "leb_size", leb);
        jb_raw(&j, ",");
        jb_u32_field(&j, "usable_lebs", usable);
        jb_raw(&j, ",");
        jb_u32_field(&j, "rootfs_mib", c->rootfs_mib);
        jb_raw(&j, ",");
        jb_u32_field(&j, "persist_mib", c->persist_mib);
        jb_raw(&j, ",");
        jb_u32_field(&j, "vid_hdr_offset", UBI_VID_HDR_OFFSET);
        jb_raw(&j, ",\"disable_fm\":1}\n");
        jb_flush(&j);
        sys_close(t.ro_fd);
        return EXIT_OK;
    }

    /* All guards passed: only NOW open for read-write and erase. */
    rw_fd = sys_open(c->dev, O_RDWR);
    if (rw_fd < 0) {
        ap_str(reason, 0, sizeof reason, "cannot open ");
        ap_str(reason, c_strlen(reason), sizeof reason, c->dev);
        ap_str(reason, c_strlen(reason), sizeof reason, " read-write");
        sys_close(t.ro_fd);
        return report_guard("ubi-init", c, EXIT_ERROR, reason);
    }
    for (b = 0; b < pebs; b++) {
        if (s_block_bad[b])
            continue;
        if (block_is_bad(rw_fd, b, t.erasesize) != 0 ||
            erase_block(rw_fd, b, t.erasesize) != 0) {
            ap_str(reason, 0, sizeof reason, "erase failed on PEB ");
            ap_u32(reason, c_strlen(reason), sizeof reason, b);
            sys_close(rw_fd);
            sys_close(t.ro_fd);
            return report_guard("ubi-init", c, EXIT_ERROR, reason);
        }
        erased++;
    }
    sys_close(rw_fd);
    sys_close(t.ro_fd);

    ctrl_fd = sys_open("/dev/ubi_ctrl", O_RDWR);
    if (ctrl_fd < 0) {
        return report_guard("ubi-init", c, EXIT_ERROR,
                            "cannot open /dev/ubi_ctrl");
    }
    {
        struct ubi_attach_req att;
        long rc;
        memset(&att, 0, sizeof att);
        att.ubi_num = -1;                     /* auto-assign */
        att.mtd_num = (int32_t)t.index;
        att.vid_hdr_offset = UBI_VID_HDR_OFFSET;   /* 2048 */
        att.max_beb_per1024 = 0;              /* kernel default (20) */
        att.disable_fm = 1;
        att.need_resv_pool = 0;
        rc = sys_ioctl(ctrl_fd, UBI_IOCATT, &att);
        sys_close(ctrl_fd);
        if (rc < 0) {
            ap_str(reason, 0, sizeof reason,
                   "UBI_IOCATT failed on mtd");
            ap_u32(reason, c_strlen(reason), sizeof reason, t.index);
            return report_guard("ubi-init", c, EXIT_ERROR, reason);
        }
        ubi_num = (rc > 0) ? (int)rc : (att.ubi_num >= 0 ? att.ubi_num : 0);
    }

    ap_str(dev, 0, sizeof dev, "/dev/ubi");
    ap_u32(dev, c_strlen(dev), sizeof dev, (uint32_t)ubi_num);
    ubi_fd = sys_open(dev, O_RDWR);
    if (ubi_fd < 0) {
        ap_str(reason, 0, sizeof reason, "cannot open ");
        ap_str(reason, c_strlen(reason), sizeof reason, dev);
        ap_str(reason, c_strlen(reason), sizeof reason,
               " (did the attach create it?)");
        return report_guard("ubi-init", c, EXIT_ERROR, reason);
    }
    if (ubi_mkvol(ubi_fd, UBI_ROOTFS_VOL_ID, "rootfs", c->rootfs_mib) != 0) {
        sys_close(ubi_fd);
        return report_guard("ubi-init", c, EXIT_ERROR,
                            "UBI_IOCMKVOL failed for rootfs");
    }
    if (ubi_mkvol(ubi_fd, UBI_PERSIST_VOL_ID, "persist", c->persist_mib) != 0) {
        sys_close(ubi_fd);
        return report_guard("ubi-init", c, EXIT_ERROR,
                            "UBI_IOCMKVOL failed for persist");
    }
    sys_close(ubi_fd);

    {
        struct jbuf j;
        memset(&j, 0, sizeof j);
        j.fd = 1;
        jb_ch(&j, '{');
        jb_str_field(&j, "status", "ok");
        jb_raw(&j, ",");
        jb_str_field(&j, "mode", "ubi-init");
        jb_raw(&j, ",");
        jb_str_field(&j, "dev", c->dev);
        jb_raw(&j, ",");
        jb_u32_field(&j, "mtd", t.index);
        jb_raw(&j, ",");
        jb_str_field(&j, "name", t.name);
        jb_raw(&j, ",");
        jb_u32_field(&j, "size", t.size);
        jb_raw(&j, ",\"dry_run\":false,");
        jb_u32_field(&j, "pebs_total", pebs);
        jb_raw(&j, ",");
        jb_u32_field(&j, "pebs_bad", bad_count);
        jb_raw(&j, ",");
        jb_u32_field(&j, "pebs_erased", erased);
        jb_raw(&j, ",");
        jb_u32_field(&j, "leb_size", leb);
        jb_raw(&j, ",");
        jb_u32_field(&j, "usable_lebs", usable);
        jb_raw(&j, ",");
        jb_u32_field(&j, "rootfs_mib", c->rootfs_mib);
        jb_raw(&j, ",");
        jb_u32_field(&j, "rootfs_vol_id", UBI_ROOTFS_VOL_ID);
        jb_raw(&j, ",\"rootfs_bytes\":");
        {
            char tmp[24];
            ap_u32(tmp, 0, sizeof tmp, c->rootfs_mib * 1048576u);
            jb_raw(&j, tmp);
        }
        jb_raw(&j, ",");
        jb_u32_field(&j, "persist_mib", c->persist_mib);
        jb_raw(&j, ",");
        jb_u32_field(&j, "persist_vol_id", UBI_PERSIST_VOL_ID);
        jb_raw(&j, ",\"persist_bytes\":");
        {
            char tmp[24];
            ap_u32(tmp, 0, sizeof tmp, c->persist_mib * 1048576u);
            jb_raw(&j, tmp);
        }
        jb_raw(&j, ",");
        jb_u32_field(&j, "ubi_num", (uint32_t)ubi_num);
        jb_raw(&j, ",");
        jb_u32_field(&j, "vid_hdr_offset", UBI_VID_HDR_OFFSET);
        jb_raw(&j, ",\"disable_fm\":1}\n");
        jb_flush(&j);
    }
    return EXIT_OK;
}

/* ------------------------------------------------------------------ */
/* Entry.                                                              */
/* ------------------------------------------------------------------ */

int tool_main(int argc, char **argv)
{
    struct cli c;
    if (argc < 2) {
        (void)write_all(2, usage_text, sizeof usage_text - 1);
        return EXIT_USAGE;
    }
    if (c_streq(argv[1], "--preflight"))
        return cmd_preflight(argc, argv);
    if (parse_cli(argc, argv, &c) != 0) {
        (void)write_all(2, usage_text, sizeof usage_text - 1);
        return EXIT_USAGE;
    }
    switch (c.mode) {
    case MODE_HELP:
        return write_all(1, usage_text, sizeof usage_text - 1) == 0
                   ? EXIT_OK
                   : EXIT_ERROR;
    case MODE_LIST:
        return cmd_list();
    case MODE_WRITE:
        return cmd_write_mtd(&c);
    case MODE_UBI_INIT:
        return cmd_ubi_init(&c);
    default:
        break;
    }
    (void)write_all(2, usage_text, sizeof usage_text - 1);
    return EXIT_USAGE;
}

#ifndef HOST_TEST
__attribute__((naked, noreturn)) void _start(void)
{
    __asm__ volatile("ldr r0, [sp]\n add r1, sp, #4\n bl tool_main\n"
                     "mov r7, #248\n svc #0\n udf #0");
}
#endif
