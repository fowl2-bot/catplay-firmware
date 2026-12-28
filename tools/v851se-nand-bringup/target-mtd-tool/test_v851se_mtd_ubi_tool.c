/*
 * test_v851se_mtd_ubi_tool.c — host unit tests for v851se_mtd_ubi_tool.c
 *
 * Compile:  gcc -O2 -g -std=gnu11 -Wall -Wextra -DHOST_TEST \
 *              -o out/test_v851se_mtd_ubi_tool test_v851se_mtd_ubi_tool.c
 *
 * The test includes the tool source (HOST_TEST) and provides:
 *   - a synthetic 128 MiB backing flash buffer (initial 0xFF) shared by
 *     all partitions, modelled with the real V851SE partition table,
 *   - a mock /sys/class/mtd tree in a real temp directory,
 *   - mocked MEMGETINFO / MEMERASE / MEMGETBADBLOCK / UBI_IOCATT /
 *     UBI_IOCDET / UBI_IOCMKVOL ioctls with kernel-accurate behaviour
 *     (MEMERASE requires an O_RDWR fd, refuses bad blocks, refuses the
 *     sacred region with an independent defence layer),
 *   - captured stdout/stderr buffers for assertions,
 *   - per-test counters asserting zero erases / zero writes / zero
 *     O_RDWR opens for every refusal vector.
 */

#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

#include "v851se_mtd_ubi_tool.c"

/* ------------------------------------------------------------------ */
/* libc passthrough wrappers (negative errno, raw syscall semantics).   */
/* ------------------------------------------------------------------ */

long host_open_raw(const char *path, long flags, long mode)
{
    int fd = open(path, (int)flags, (mode_t)mode);
    return fd < 0 ? -errno : (long)fd;
}

long host_read_raw(long fd, void *buf, long n)
{
    ssize_t r = read((int)fd, buf, (size_t)n);
    return r < 0 ? -errno : (long)r;
}

long host_write_raw(long fd, const void *buf, long n)
{
    ssize_t r = write((int)fd, buf, (size_t)n);
    return r < 0 ? -errno : (long)r;
}

long host_close_raw(long fd)
{
    return close((int)fd) < 0 ? -errno : 0;
}

long host_lseek_raw(long fd, long off, long whence)
{
    off_t r = lseek((int)fd, (off_t)off, (int)whence);
    return r < 0 ? -errno : (long)r;
}

/* ------------------------------------------------------------------ */
/* Mock device model.                                                   */
/* ------------------------------------------------------------------ */

#define MOCK_BLOCK_BYTES 131072u
#define MOCK_PAGE_BYTES 2048u
#define MOCK_BLOCKS 1024u                       /* 128 MiB / 128 KiB */
#define FLASH_BYTES (MOCK_BLOCKS * MOCK_BLOCK_BYTES)
#define MOCK_FD_BASE 1000
#define MOCK_FD_SLOTS 64

enum { FK_NONE = 0, FK_MTD, FK_UBI_CTRL, FK_UBI_DEV };

struct mock_part {
    int present;
    int expose_offset;
    int writable;             /* MTD_WRITEABLE in MEMGETINFO flags */
    char name[32];
    uint32_t offset, size, erasesize, writesize, oobsize;
};

struct mock_fd {
    int used;
    int kind;
    uint32_t dev;
    long off;
    int writable;
};

static struct mock_part g_parts[MTD_SCAN_MAX];
static uint8_t *g_flash;
static uint8_t g_bad[MOCK_BLOCKS];
static struct mock_fd g_fds[MOCK_FD_SLOTS];

static uint32_t g_erases, g_writes, g_rdwr_opens;
static int g_sacred_hit;                 /* mock defence layer trip */
static int g_flip_block = -1;            /* global block to corrupt on write */
static int g_flip_done;

static uint32_t g_ubi_attaches, g_ubi_detaches, g_mkvol_count;
static struct {
    int32_t ubi_num_req, mtd_num, vid_hdr_offset, ubi_num_back;
    int16_t max_beb_per1024;
    int8_t disable_fm, need_resv_pool;
} g_attach;
static struct {
    int used;
    int32_t vol_id, alignment;
    int64_t bytes;
    int8_t vol_type;
    uint8_t flags;
    int16_t name_len;
    char name[128];
} g_vols[8];

/* captured stdout / stderr */
static char g_out[262144];
static size_t g_out_len;
static char g_err[262144];
static size_t g_err_len;

static char g_root[512];                 /* temp sysfs root */
static char g_dir_stream[600], g_dir_boot0[600], g_dir_blk[600], g_dir_big[600], g_dir_full[600];
static char g_dir_slice[600], g_dir_mtd5[700];

/* ------------------------------------------------------------------ */
/* Sysfs tree helpers.                                                  */
/* ------------------------------------------------------------------ */

static void mkdir_ignore(const char *path)
{
    (void)mkdir(path, 0755);
}

static void sysfs_dir(char *out, size_t cap, uint32_t n)
{
    snprintf(out, cap, "%s/sys/class/mtd/mtd%u", g_root, n);
}

static void sysfs_chain(void)
{
    char p[1024];
    snprintf(p, sizeof p, "%s/sys", g_root);
    mkdir_ignore(p);
    snprintf(p, sizeof p, "%s/sys/class", g_root);
    mkdir_ignore(p);
    snprintf(p, sizeof p, "%s/sys/class/mtd", g_root);
    mkdir_ignore(p);
}

static void sysfs_write_attr(uint32_t n, const char *attr, const char *val)
{
    char dir[600], path[700];
    FILE *f;
    sysfs_dir(dir, sizeof dir, n);
    mkdir_ignore(dir);
    snprintf(path, sizeof path, "%s/%s", dir, attr);
    f = fopen(path, "w");
    if (!f) {
        fprintf(stderr, "test: cannot create %s\n", path);
        exit(2);
    }
    fputs(val, f);
    fclose(f);
}

static void sysfs_remove_device(uint32_t n)
{
    static const char *const attrs[] = {
        "name", "offset", "size", "erasesize", "writesize", "oobsize"
    };
    char dir[600], path[700];
    sysfs_dir(dir, sizeof dir, n);
    for (size_t i = 0; i < sizeof attrs / sizeof attrs[0]; i++) {
        snprintf(path, sizeof path, "%s/%s", dir, attrs[i]);
        (void)unlink(path);
    }
    (void)rmdir(dir);
}

static void part_set(uint32_t n, const char *name, uint32_t offset,
                     uint32_t size, int writable, int expose_offset,
                     uint32_t erasesize, uint32_t writesize)
{
    struct mock_part *p = &g_parts[n];
    memset(p, 0, sizeof *p);
    p->present = 1;
    p->expose_offset = expose_offset;
    p->writable = writable;
    snprintf(p->name, sizeof p->name, "%s", name);
    p->offset = offset;
    p->size = size;
    p->erasesize = erasesize;
    p->writesize = writesize;
    p->oobsize = 64;
}

static void sysfs_sync_part(uint32_t n)
{
    struct mock_part *p = &g_parts[n];
    char v[64];
    if (!p->present)
        return;
    snprintf(v, sizeof v, "%s\n", p->name);
    sysfs_write_attr(n, "name", v);
    snprintf(v, sizeof v, "%u\n", p->offset);
    sysfs_write_attr(n, "offset", v);
    snprintf(v, sizeof v, "%u\n", p->size);
    sysfs_write_attr(n, "size", v);
    snprintf(v, sizeof v, "%u\n", p->erasesize);
    sysfs_write_attr(n, "erasesize", v);
    snprintf(v, sizeof v, "%u\n", p->writesize);
    sysfs_write_attr(n, "writesize", v);
    snprintf(v, sizeof v, "%u\n", p->oobsize);
    sysfs_write_attr(n, "oobsize", v);
    if (!p->expose_offset) {
        char path[700];
        sysfs_dir(path, sizeof path, 0);
        snprintf(path, sizeof path, "%s/sys/class/mtd/mtd%u/offset", g_root, n);
        (void)unlink(path);
    }
}

static void mock_reset(void)
{
    memset(g_fds, 0, sizeof g_fds);
    memset(g_parts, 0, sizeof g_parts);
    for (uint32_t n = 6; n < MTD_SCAN_MAX; n++)
        sysfs_remove_device(n);

    /* Real V851SE / F35SQA001G partition map. */
    part_set(0, "boot0", 0x00000000u, 0x00100000u, 1, 1, 131072u, 2048u);
    part_set(1, "uboot", 0x00100000u, 0x00300000u, 1, 1, 131072u, 2048u);
    part_set(2, "secure_storage", 0x00400000u, 0x00100000u, 0, 1, 131072u, 2048u);
    part_set(3, "fit_a", 0x00500000u, 0x01000000u, 1, 1, 131072u, 2048u);
    part_set(4, "fit_b", 0x01500000u, 0x01000000u, 1, 1, 131072u, 2048u);
    part_set(5, "ubi", 0x02500000u, 0x05b00000u, 1, 1, 131072u, 2048u);
    for (uint32_t n = 0; n < 6; n++)
        sysfs_sync_part(n);

    memset(g_flash, 0xFF, FLASH_BYTES);
    memset(g_bad, 0, sizeof g_bad);
    g_erases = g_writes = g_rdwr_opens = 0;
    g_sacred_hit = 0;
    g_flip_block = -1;
    g_flip_done = 0;
    g_ubi_attaches = g_ubi_detaches = g_mkvol_count = 0;
    memset(&g_attach, 0, sizeof g_attach);
    memset(g_vols, 0, sizeof g_vols);
    g_out_len = g_err_len = 0;
}

/* ------------------------------------------------------------------ */
/* Mock syscall layer.                                                  */
/* ------------------------------------------------------------------ */

static struct mock_fd *mock_fd_slot(long fd)
{
    if (fd < MOCK_FD_BASE || fd >= MOCK_FD_BASE + MOCK_FD_SLOTS)
        return NULL;
    struct mock_fd *f = &g_fds[fd - MOCK_FD_BASE];
    return f->used ? f : NULL;
}

static long mock_alloc_fd(int kind, uint32_t dev, int writable)
{
    for (int i = 0; i < MOCK_FD_SLOTS; i++) {
        struct mock_fd *f = &g_fds[i];
        if (!f->used) {
            f->used = 1;
            f->kind = kind;
            f->dev = dev;
            f->off = 0;
            f->writable = writable;
            return MOCK_FD_BASE + i;
        }
    }
    return -24; /* EMFILE */
}

static int parse_mock_dev(const char *path, const char *prefix, uint32_t *num)
{
    size_t plen = strlen(prefix);
    if (strncmp(path, prefix, plen) != 0)
        return 0;
    const char *p = path + plen;
    if (*p < '0' || *p > '9')
        return 0;
    uint32_t v = 0, digits = 0;
    while (*p >= '0' && *p <= '9') {
        v = v * 10 + (uint32_t)(*p - '0');
        p++;
        if (++digits > 2)
            return 0;
    }
    if (*p)
        return 0;
    *num = v;
    return 1;
}

long mock_open(const char *path, long flags, long mode)
{
    uint32_t n;
    if (strncmp(path, "/sys/", 5) == 0) {
        /* translate into the test's temp sysfs tree */
        char translated[1024];
        snprintf(translated, sizeof translated, "%s%s", g_root, path);
        return host_open_raw(translated, flags, mode);
    }
    if (parse_mock_dev(path, "/dev/mtd", &n)) {
        if (n >= MTD_SCAN_MAX || !g_parts[n].present)
            return -2; /* ENOENT */
        int writable = (flags & O_RDWR) == O_RDWR;
        if (writable)
            g_rdwr_opens++;
        return mock_alloc_fd(FK_MTD, n, writable);
    }
    if (strcmp(path, "/dev/ubi_ctrl") == 0)
        return mock_alloc_fd(FK_UBI_CTRL, 0, 1);
    if (parse_mock_dev(path, "/dev/ubi", &n))
        return mock_alloc_fd(FK_UBI_DEV, n, 1);
    return MOCK_NOT_MINE;
}

long mock_read(long fd, void *buf, long count)
{
    struct mock_fd *f = mock_fd_slot(fd);
    if (!f)
        return MOCK_NOT_MINE;
    if (f->kind != FK_MTD)
        return -9; /* EBADF */
    struct mock_part *p = &g_parts[f->dev];
    if ((uint64_t)f->off >= p->size)
        return 0;
    long n = count;
    if ((uint64_t)f->off + (uint64_t)n > p->size)
        n = (long)(p->size - (uint64_t)f->off);
    memcpy(buf, g_flash + p->offset + f->off, (size_t)n);
    f->off += n;
    return n;
}

static int range_hits_sacred(uint64_t gstart, uint64_t len)
{
    return gstart < SACRED_END && gstart + len > SACRED_START;
}

long mock_write(long fd, const void *buf, long count)
{
    if (fd == 1) {
        if (g_out_len + (size_t)count < sizeof g_out) {
            memcpy(g_out + g_out_len, buf, (size_t)count);
            g_out_len += (size_t)count;
            g_out[g_out_len] = 0;
        }
        return count;
    }
    if (fd == 2) {
        if (g_err_len + (size_t)count < sizeof g_err) {
            memcpy(g_err + g_err_len, buf, (size_t)count);
            g_err_len += (size_t)count;
            g_err[g_err_len] = 0;
        }
        return count;
    }
    struct mock_fd *f = mock_fd_slot(fd);
    if (!f)
        return MOCK_NOT_MINE;
    if (f->kind != FK_MTD)
        return -9;
    if (!f->writable)
        return -9; /* kernel refuses write() without FMODE_WRITE */
    struct mock_part *p = &g_parts[f->dev];
    if (count <= 0)
        return -22;
    if (p->writesize == 0 ||
        ((uint64_t)f->off % p->writesize) ||
        ((uint64_t)count % p->writesize))
        return -22; /* page alignment, like mtdchar */
    if ((uint64_t)f->off + (uint64_t)count > p->size)
        return -22;
    uint64_t goff = p->offset + (uint64_t)f->off;
    if (range_hits_sacred(goff, (uint64_t)count)) {
        g_sacred_hit = 1;
        return -5; /* defence layer: never program the sacred region */
    }
    /* NAND semantics: may only program 0xFF cells (tool must erase first) */
    for (long i = 0; i < count; i++) {
        if (g_flash[goff + i] != 0xFF)
            return -5; /* EIO like a real NAND program failure */
    }
    memcpy(g_flash + goff, buf, (size_t)count);
    if (g_flip_block >= 0 && !g_flip_done) {
        uint32_t gb = (uint32_t)(goff / MOCK_BLOCK_BYTES);
        if (gb == (uint32_t)g_flip_block && count >= 2) {
            g_flash[goff + count / 2] ^= 0x01;
            g_flip_done = 1;
        }
    }
    g_writes++;
    f->off += count;
    return count;
}

long mock_close(long fd)
{
    struct mock_fd *f = mock_fd_slot(fd);
    if (!f)
        return MOCK_NOT_MINE;
    memset(f, 0, sizeof *f);
    return 0;
}

long mock_ioctl(long fd, unsigned long req, void *arg)
{
    struct mock_fd *f = mock_fd_slot(fd);
    if (!f)
        return MOCK_NOT_MINE;

    if (req == (unsigned long)MEMGETINFO) {
        if (f->kind != FK_MTD)
            return -25;
        struct mtd_info_user *info = arg;
        struct mock_part *p = &g_parts[f->dev];
        memset(info, 0, sizeof *info);
        info->type = 4; /* MTD_NANDFLASH */
        info->flags = p->writable ? 0x400u /* MTD_WRITEABLE */ : 0;
        info->size = p->size;
        info->erasesize = p->erasesize;
        info->writesize = p->writesize;
        info->oobsize = p->oobsize;
        return 0;
    }
    if (req == (unsigned long)MEMERASE) {
        if (f->kind != FK_MTD)
            return -25;
        if (!f->writable)
            return -13; /* EACCES: kernel requires FMODE_WRITE */
        struct mock_part *p = &g_parts[f->dev];
        struct erase_info_user *e = arg;
        if (p->erasesize == 0 || e->start % p->erasesize || e->length % p->erasesize ||
            e->start + e->length > p->size)
            return -22;
        uint64_t gs = p->offset + e->start;
        if (range_hits_sacred(gs, e->length)) {
            g_sacred_hit = 1;
            return -5; /* defence layer: never erase the sacred region */
        }
        for (uint64_t o = 0; o < e->length; o += p->erasesize) {
            uint32_t gb = (uint32_t)((gs + o) / MOCK_BLOCK_BYTES);
            if (g_bad[gb])
                return -5; /* kernel refuses erasing a bad block */
        }
        memset(g_flash + gs, 0xFF, e->length);
        g_erases++;
        return 0;
    }
    if (req == (unsigned long)MEMGETBADBLOCK) {
        if (f->kind != FK_MTD)
            return -25;
        struct mock_part *p = &g_parts[f->dev];
        uint64_t *o = arg;
        if (p->erasesize == 0 || *o % p->erasesize ||
            *o >= p->size)
            return -22;
        uint32_t gb = (uint32_t)(p->offset / MOCK_BLOCK_BYTES + *o / p->erasesize);
        return g_bad[gb] ? 1 : 0;
    }
    if (req == (unsigned long)UBI_IOCATT) {
        if (f->kind != FK_UBI_CTRL)
            return -25;
        struct ubi_attach_req *r = arg;
        g_attach.ubi_num_req = r->ubi_num;
        g_attach.mtd_num = r->mtd_num;
        g_attach.vid_hdr_offset = r->vid_hdr_offset;
        g_attach.max_beb_per1024 = r->max_beb_per1024;
        g_attach.disable_fm = r->disable_fm;
        g_attach.need_resv_pool = r->need_resv_pool;
        g_ubi_attaches++;
        r->ubi_num = 0; /* kernel writes the assigned number back */
        return 0;
    }
    if (req == (unsigned long)UBI_IOCDET) {
        if (f->kind != FK_UBI_CTRL)
            return -25;
        g_ubi_detaches++;
        return 0;
    }
    if (req == (unsigned long)UBI_IOCMKVOL) {
        if (f->kind != FK_UBI_DEV)
            return -25;
        struct ubi_mkvol_req *r = arg;
        if (g_mkvol_count < 8) {
            struct mock_fd dummy;
            (void)dummy;
            g_vols[g_mkvol_count].used = 1;
            g_vols[g_mkvol_count].vol_id = r->vol_id;
            g_vols[g_mkvol_count].alignment = r->alignment;
            g_vols[g_mkvol_count].bytes = r->bytes;
            g_vols[g_mkvol_count].vol_type = r->vol_type;
            g_vols[g_mkvol_count].flags = r->flags;
            g_vols[g_mkvol_count].name_len = r->name_len;
            memcpy(g_vols[g_mkvol_count].name, r->name, sizeof r->name);
        }
        g_mkvol_count++;
        return 0;
    }
    return -25; /* ENOTTY */
}

long mock_lseek(long fd, long offset, long whence)
{
    struct mock_fd *f = mock_fd_slot(fd);
    if (!f)
        return MOCK_NOT_MINE;
    if (f->kind != FK_MTD)
        return -29; /* ESPIPE */
    struct mock_part *p = &g_parts[f->dev];
    long off = f->off;
    if (whence == 0)
        off = offset;
    else if (whence == 1)
        off += offset;
    else if (whence == 2)
        off = (long)p->size + offset;
    else
        return -22;
    if (off < 0 || (uint64_t)off > p->size)
        return -22;
    f->off = off;
    return off;
}

/* ------------------------------------------------------------------ */
/* Test harness helpers.                                               */
/* ------------------------------------------------------------------ */

static int g_fail;
static int g_checks;

#define CHECK(cond)                                                       \
    do {                                                                  \
        g_checks++;                                                       \
        if (!(cond)) {                                                    \
            g_fail++;                                                     \
            printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);        \
        }                                                                 \
    } while (0)

static int run_tool(const char *const *args)
{
    char *argv[32];
    int n = 0, i = 0;
    /* tool_main skips argv[0] like a real main() */
    argv[n++] = (char *)"v851se_mtd_ubi_tool";
    while (args[i] && n < 30)
        argv[n++] = (char *)args[i++];
    return tool_main(n, argv);
}

static int out_contains(const char *needle)
{
    return strstr(g_out, needle) != NULL;
}

static int err_contains(const char *needle)
{
    return strstr(g_err, needle) != NULL;
}

static uint8_t pattern_byte(long i, unsigned seed)
{
    uint32_t v = (uint32_t)seed + (uint32_t)i * 7u;
    return (uint8_t)(v & 0xFFu);
}

static void make_pattern_file(const char *path, long size, unsigned seed)
{
    uint8_t buf[4096];
    long done = 0;
    FILE *f = fopen(path, "wb");
    if (!f) {
        fprintf(stderr, "test: cannot create %s\n", path);
        exit(2);
    }
    for (long i = 0; i < (long)sizeof buf; i++)
        buf[i] = pattern_byte(i, seed);
    while (done < size) {
        long n = size - done;
        if (n > (long)sizeof buf)
            n = (long)sizeof buf;
        if (fwrite(buf, 1, (size_t)n, f) != (size_t)n) {
            fprintf(stderr, "test: short write to %s\n", path);
            exit(2);
        }
        done += n;
    }
    fclose(f);
}

/* verify flash[goff .. goff+n) equals the pattern starting at index first */
static long count_mismatch(uint64_t goff, long first, long n, unsigned seed)
{
    long bad = 0;
    for (long i = 0; i < n; i++)
        if (g_flash[goff + i] != pattern_byte(first + i, seed))
            bad++;
    return bad;
}

static int region_is_ff(uint64_t goff, long n)
{
    for (long i = 0; i < n; i++)
        if (g_flash[goff + i] != 0xFF)
            return 0;
    return 1;
}

static int sacred_region_untouched(void)
{
    return region_is_ff(SACRED_START, SACRED_END - SACRED_START);
}

/* ------------------------------------------------------------------ */
/* Tests.                                                              */
/* ------------------------------------------------------------------ */

static void test_help(void)
{
    mock_reset();
    const char *const args[] = {"--help", NULL};
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(out_contains("Usage: v851se_mtd_ubi_tool"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
}

static void test_list_mtd(void)
{
    mock_reset();
    g_bad[3] = 1;    /* boot0 local block 3 */
    g_bad[41] = 1;   /* fit_a local block 1 (base 40) */
    const char *const args[] = {"--list-mtd", NULL};
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_rdwr_opens == 0);
    CHECK(g_sacred_hit == 0);
    CHECK(out_contains("{\"index\":0,\"name\":\"boot0\""));
    CHECK(out_contains("\"size\":1048576"));
    CHECK(out_contains("{\"index\":1,\"name\":\"uboot\""));
    CHECK(out_contains("{\"index\":2,\"name\":\"secure_storage\""));
    CHECK(out_contains("\"offset\":4194304"));
    CHECK(out_contains("{\"index\":3,\"name\":\"fit_a\""));
    CHECK(out_contains("\"size\":16777216"));
    CHECK(out_contains("{\"index\":4,\"name\":\"fit_b\""));
    CHECK(out_contains("{\"index\":5,\"name\":\"ubi\""));
    CHECK(out_contains("\"size\":95420416"));
    CHECK(out_contains("\"erasesize\":131072"));
    CHECK(out_contains("\"writesize\":2048"));
    CHECK(out_contains("\"oobsize\":64"));
    CHECK(out_contains("\"bad_blocks\":[3]}"));    /* mtd0 local block 3 */
    CHECK(out_contains("\"bad_blocks\":[1]}"));    /* mtd3 local block 1 (global 41) */
    CHECK(out_contains("\"bad_blocks\":[]}"));    /* good partitions */
    /* exactly six devices listed */
    int count = 0;
    for (const char *p = g_out; (p = strstr(p, "\"index\":")) != NULL; p += 8)
        count++;
    CHECK(count == 6);
    /* read-only: nothing was erased or written anywhere */
    CHECK(g_erases == 0 && g_writes == 0);
}

static void test_write_stream_ok(void)
{
    mock_reset();
    g_bad[10] = 1;   /* uboot local block 2 (base 8) -> data shifts forward */
    memset(g_flash + 0x100000u + 10u * 131072u, 0x44, 131072); /* stale tail */
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd1",
        "--expect-name", "uboot", "--expect-size", "3145728",
        "--input", g_dir_stream, "--mode", "stream", NULL
    };
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_sacred_hit == 0);
    CHECK(g_rdwr_opens == 1);
    CHECK(g_erases == 23);             /* 3 written + 20 trailing good blocks */
    CHECK(g_writes == 147);            /* 64 + 64 + 19 pages */
    /* chunk placement: 0->blk0, 1->blk1, 2->blk3 (bad blk2 skipped) */
    CHECK(count_mismatch(0x100000u, 0, 131072, 0x5A) == 0);
    CHECK(count_mismatch(0x120000u, 131072, 131072, 0x5A) == 0);
    CHECK(count_mismatch(0x160000u, 262144, 37856, 0x5A) == 0);
    /* trailing partial page padded with 0xFF + erased tail */
    CHECK(region_is_ff(0x160000u + 38912, 131072 - 38912));
    /* the bad block was left in erased state */
    CHECK(region_is_ff(0x140000u, 131072));
    /* trailing good block 10 was erased (stale Stage-N1 tail removed) */
    CHECK(region_is_ff(0x100000u + 10u * 131072u, 131072));
    CHECK(sacred_region_untouched());
    CHECK(out_contains("\"status\":\"ok\""));
    CHECK(out_contains("\"verify\":\"ok\""));
    CHECK(out_contains("\"blocks_written\":3"));
    CHECK(out_contains("\"bad_skipped\":1"));
    CHECK(out_contains("\"trailing_erased\":20"));
}

static void test_write_stream_verify_fail(void)
{
    mock_reset();
    g_flip_block = 8;  /* corrupt a bit inside uboot local block 0 */
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd1",
        "--expect-name", "uboot", "--expect-size", "3145728",
        "--input", g_dir_stream, "--mode", "stream", NULL
    };
    CHECK(run_tool(args) == EXIT_VERIFY_FAILED);
    CHECK(g_flip_done == 1);
    CHECK(err_contains("VERIFY FAILED"));
    CHECK(err_contains("read-back mismatch"));
    CHECK(out_contains("\"status\":\"verify_failed\""));
    CHECK(sacred_region_untouched());
}

static void test_write_fixed_ok(void)
{
    mock_reset();
    g_bad[5] = 1;    /* boot0 local block 5: skipped WITHOUT shifting */
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd0",
        "--expect-name", "boot0", "--expect-size", "1048576",
        "--input", g_dir_boot0, "--mode", "fixed", NULL
    };
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_sacred_hit == 0);
    CHECK(g_erases == 7);
    CHECK(g_writes == 7 * 64);
    for (uint32_t i = 0; i < 8; i++) {
        if (i == 5)
            continue;  /* bad block stays erased */
        CHECK(count_mismatch((uint64_t)i * 131072u, (long)(i * 131072),
                             131072, 0xA7) == 0);
    }
    /* copy at block index 5 was dropped, not shifted into block 6 */
    CHECK(region_is_ff(5u * 131072u, 131072));
    CHECK(count_mismatch(6u * 131072u, 6 * 131072, 131072, 0xA7) == 0);
    CHECK(out_contains("\"verify\":\"ok\""));
    CHECK(out_contains("\"blocks_written\":7"));
    CHECK(out_contains("\"bad_skipped\":1"));
    CHECK(sacred_region_untouched());
}

static void test_write_fixed_wrong_size(void)
{
    mock_reset();
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd0",
        "--expect-name", "boot0", "--expect-size", "1048576",
        "--input", g_dir_stream, "--mode", "fixed", NULL
    };
    CHECK(run_tool(args) == EXIT_ERROR);
    CHECK(err_contains("fixed mode requires a packed 1 MiB"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
}

static void test_write_input_too_large(void)
{
    mock_reset();
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd1",
        "--expect-name", "uboot", "--expect-size", "3145728",
        "--input", g_dir_big, NULL
    };
    CHECK(run_tool(args) == EXIT_ERROR);
    CHECK(err_contains("larger than the partition"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
}

static void test_write_dry_run(void)
{
    mock_reset();
    g_bad[10] = 1;
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd1",
        "--expect-name", "uboot", "--expect-size", "3145728",
        "--input", g_dir_stream, "--mode", "stream", "--dry-run", NULL
    };
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_erases == 0);
    CHECK(g_writes == 0);
    CHECK(g_rdwr_opens == 0);
    CHECK(g_sacred_hit == 0);
    CHECK(region_is_ff(0x100000u, 3u * 131072u));  /* untouched */
    CHECK(out_contains("\"dry_run\":true"));
    CHECK(out_contains("\"blocks_planned\":3"));
    CHECK(out_contains("\"bad_skipped\":1"));
    CHECK(out_contains("\"trailing_erase_blocks\":20"));
}

static void test_write_preserve_ok(void)
{
    mock_reset();
    g_bad[10] = 1;   /* uboot local block 2 (base 8): identity skip, no shift */
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd1",
        "--expect-name", "uboot", "--expect-size", "3145728",
        "--input", g_dir_full, "--mode", "preserve", NULL
    };
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_sacred_hit == 0);
    CHECK(g_rdwr_opens == 1);
    CHECK(g_erases == 23);
    CHECK(g_writes == 23 * 64);
    CHECK(region_is_ff(0x100000u + 2u * 131072u, 131072));
    for (uint32_t i = 0; i < 24; i++) {
        if (i == 2)
            continue;
        CHECK(count_mismatch(0x100000u + (uint64_t)i * 131072u,
                             (long)(i * 131072), 131072, 0x6B) == 0);
    }
    CHECK(out_contains("\"write_mode\":\"preserve\""));
    CHECK(out_contains("\"blocks_written\":23"));
    CHECK(out_contains("\"bad_skipped\":1"));
    CHECK(out_contains("\"trailing_erased\":0"));
}

static void test_write_preserve_wrong_size(void)
{
    mock_reset();
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd1",
        "--expect-name", "uboot", "--expect-size", "3145728",
        "--input", g_dir_stream, "--mode", "preserve", NULL
    };
    CHECK(run_tool(args) == EXIT_ERROR);
    CHECK(err_contains("preserve mode requires a full-partition image"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
}

static void test_write_stream_mtd5_stale_tail(void)
{
    mock_reset();
    part_set(5, "persist", 0x02500000u, 0x05b00000u, 1, 1, 131072u, 2048u);
    sysfs_sync_part(5);
    g_bad[296 + 676] = 1;  /* chip-global 972 = mtd5-local 676 */
    memset(g_flash + 0x02500000u + 16u * 131072u, 0x77, 131072);
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd5",
        "--expect-name", "persist", "--expect-size", "95420416",
        "--input", g_dir_stream, "--mode", "stream", NULL
    };
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_sacred_hit == 0);
    CHECK(g_erases == 3 + 724);  /* 3 written + all 724 trailing good blocks */
    CHECK(region_is_ff(0x02500000u + 16u * 131072u, 131072));
    CHECK(out_contains("\"write_mode\":\"stream\""));
    CHECK(out_contains("\"blocks_written\":3"));
    CHECK(out_contains("\"bad_skipped\":1"));
    CHECK(out_contains("\"trailing_erased\":724"));
}

static void test_preflight_all_targets_before_write(void)
{
    mock_reset();
    part_set(5, "persist", 0x02500000u, 0x05b00000u, 1, 1, 131072u, 2048u);
    sysfs_sync_part(5);
    const char *const args[] = {
        "--preflight",
        "--target", "/dev/mtd1", "uboot", "3145728", "stream", g_dir_full,
        "--target", "/dev/mtd5", "persist", "95420416", "stream", g_dir_stream,
        NULL
    };
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
    CHECK(g_sacred_hit == 0);
    CHECK(out_contains("\"mode\":\"preflight\""));
    CHECK(out_contains("\"name\":\"uboot\""));
    CHECK(out_contains("\"name\":\"persist\""));
}

static void test_preflight_refuses_any_mismatch(void)
{
    mock_reset();
    const char *const args[] = {
        "--preflight",
        "--target", "/dev/mtd1", "uboot", "3145728", "stream", g_dir_full,
        "--target", "/dev/mtd5", "persist", "95420416", "stream", g_dir_stream,
        NULL
    };
    CHECK(run_tool(args) == EXIT_REFUSED);
    CHECK(err_contains("name mismatch"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
    CHECK(g_sacred_hit == 0);
}

static void test_write_preserve_slice_mtd5_bad676(void)
{
    mock_reset();
    g_bad[296 + 676] = 1;                    /* chip-global 972 */
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd5",
        "--expect-name", "ubi", "--expect-size", "95420416",
        "--input", g_dir_slice,
        "--input-offset", "88473600", "--input-size", "393216",
        "--mode", "preserve", NULL
    };
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_sacred_hit == 0);
    CHECK(g_rdwr_opens == 1);
    CHECK(g_erases == 2);                 /* local 675 and 677; 676 skipped */
    CHECK(g_writes == 2 * 64);
    CHECK(region_is_ff(0x02500000u + 674u * 131072u, 131072));
    CHECK(region_is_ff(0x02500000u + 676u * 131072u, 131072));
    CHECK(region_is_ff(0x02500000u + 678u * 131072u, 131072));
    CHECK(count_mismatch(0x02500000u + 675u * 131072u, 0, 131072, 0xC3) == 0);
    CHECK(count_mismatch(0x02500000u + 677u * 131072u,
                         2L * 131072L, 131072, 0xC3) == 0);
    CHECK(out_contains("\"write_mode\":\"preserve\""));
    CHECK(out_contains("\"input_offset\":88473600"));
    CHECK(out_contains("\"blocks_written\":2"));
    CHECK(out_contains("\"bad_skipped\":1"));
    CHECK(out_contains("\"verify\":\"ok\""));
}

static void test_write_preserve_slice_stdin(void)
{
    mock_reset();
    g_bad[10] = 1;   /* uboot local block 2 (base 8) */
    int saved = dup(0);
    CHECK(saved >= 0);
    int fd = open(g_dir_slice, O_RDONLY);
    CHECK(fd >= 0);
    if (fd >= 0 && saved >= 0) {
        CHECK(dup2(fd, 0) == 0);
        close(fd);
        const char *const args[] = {
            "--write-mtd", "--dev", "/dev/mtd1",
            "--expect-name", "uboot", "--expect-size", "3145728",
            "--input", "-", "--input-offset", "131072",
            "--input-size", "393216", "--mode", "preserve", NULL
        };
        CHECK(run_tool(args) == EXIT_OK);
        (void)dup2(saved, 0);
        close(saved);
    }
    CHECK(g_rdwr_opens == 1);
    CHECK(g_erases == 2);                /* blocks 1 and 3; block 2 is bad */
    CHECK(region_is_ff(0x100000u + 0u * 131072u, 131072));
    CHECK(region_is_ff(0x100000u + 2u * 131072u, 131072));
    CHECK(region_is_ff(0x100000u + 4u * 131072u, 131072));
    CHECK(count_mismatch(0x100000u + 1u * 131072u, 0, 131072, 0xC3) == 0);
    CHECK(count_mismatch(0x100000u + 3u * 131072u,
                         2L * 131072L, 131072, 0xC3) == 0);
    CHECK(out_contains("\"input\":\"-\""));
    CHECK(out_contains("\"verify\":\"ok\""));
}

static void test_write_preserve_slice_preflight(void)
{
    mock_reset();
    part_set(5, "persist", 0x02500000u, 0x05b00000u, 1, 1, 131072u, 2048u);
    sysfs_sync_part(5);
    g_bad[296 + 676] = 1;
    const char *const args[] = {
        "--preflight",
        "--target", "/dev/mtd5", "persist", "95420416", "preserve",
        g_dir_slice, "88473600", "393216",
        NULL
    };
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
    CHECK(g_sacred_hit == 0);
    CHECK(out_contains("\"write_mode\":\"preserve\""));
    CHECK(out_contains("\"input_offset\":88473600"));
    CHECK(out_contains("\"chunk_blocks\":3"));
    CHECK(out_contains("\"bad_skipped\":1"));
}

static void test_write_preserve_slice_refusals(void)
{
    mock_reset();
    const char *const unaligned[] = {
        "--write-mtd", "--dev", "/dev/mtd5",
        "--expect-name", "ubi", "--expect-size", "95420416",
        "--input", g_dir_slice, "--input-offset", "131073",
        "--input-size", "393216", "--mode", "preserve", NULL
    };
    CHECK(run_tool(unaligned) == EXIT_ERROR);
    CHECK(err_contains("aligned to erase block size"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);

    const char *const exceed[] = {
        "--write-mtd", "--dev", "/dev/mtd5",
        "--expect-name", "ubi", "--expect-size", "95420416",
        "--input", g_dir_slice,
        "--input-offset", "95420416", "--input-size", "393216",
        "--mode", "preserve", NULL
    };
    CHECK(run_tool(exceed) == EXIT_ERROR);
    CHECK(err_contains("exceeds partition"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);

    const char *const stream_off[] = {
        "--write-mtd", "--dev", "/dev/mtd1",
        "--expect-name", "uboot", "--expect-size", "3145728",
        "--input", g_dir_stream, "--input-offset", "131072",
        "--mode", "stream", NULL
    };
    CHECK(run_tool(stream_off) == EXIT_USAGE);
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);

    const char *const stdin_no_size[] = {
        "--write-mtd", "--dev", "/dev/mtd1",
        "--expect-name", "uboot", "--expect-size", "3145728",
        "--input", "-", "--mode", "preserve", NULL
    };
    CHECK(run_tool(stdin_no_size) == EXIT_ERROR);
    CHECK(err_contains("requires explicit --input-size"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
}

static void test_write_preserve_mtd5_full_bad676(void)
{
    mock_reset();
    g_bad[296 + 676] = 1;
    make_pattern_file(g_dir_mtd5, 95420416L, 0xD5);
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd5",
        "--expect-name", "ubi", "--expect-size", "95420416",
        "--input", g_dir_mtd5, "--mode", "preserve", NULL
    };
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_rdwr_opens == 1);
    CHECK(g_erases == 727);
    CHECK(g_writes == 727 * 64);
    CHECK(region_is_ff(0x02500000u + 676u * 131072u, 131072));
    for (uint32_t i = 0; i < 728; i++) {
        if (i == 676)
            continue;
        CHECK(count_mismatch(0x02500000u + (uint64_t)i * 131072u,
                             (long)((uint64_t)i * 131072u), 131072, 0xD5) == 0);
    }
    CHECK(out_contains("\"blocks_written\":727"));
    CHECK(out_contains("\"bad_skipped\":1"));
    CHECK(out_contains("\"verify\":\"ok\""));
    (void)unlink(g_dir_mtd5);
}

/* ---- secure_storage refusal vectors (ironclad) ---- */

static void test_refuse_mtd2_write(void)
{
    mock_reset();
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd2",
        "--expect-name", "secure_storage", "--expect-size", "1048576",
        "--input", g_dir_stream, NULL
    };
    CHECK(run_tool(args) == EXIT_REFUSED);
    CHECK(err_contains("REFUSED"));
    CHECK(err_contains("mtd2 is the sacred secure_storage"));
    CHECK(out_contains("\"status\":\"refused\""));
    CHECK(g_erases == 0 && g_writes == 0);
    CHECK(g_rdwr_opens == 0);      /* guard fires before any O_RDWR open */
    CHECK(g_sacred_hit == 0);
    CHECK(sacred_region_untouched());
}

static void test_refuse_mtd2_ubi_init(void)
{
    mock_reset();
    const char *const args[] = {
        "--ubi-init", "--dev", "/dev/mtd2",
        "--expect-name", "ubi", "--expect-size", "95420416",
        "--rootfs-mib", "64", "--persist-mib", "16", NULL
    };
    CHECK(run_tool(args) == EXIT_REFUSED);
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
    CHECK(g_ubi_attaches == 0 && g_mkvol_count == 0);
    CHECK(sacred_region_untouched());
}

static void test_refuse_forged_label(void)
{
    mock_reset();
    /* a forged partition labelled like the sacred one on a different index */
    part_set(6, "Secure_Storage", 0x00600000u, 0x00100000u, 1, 1, 131072u, 2048u);
    sysfs_sync_part(6);
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd6",
        "--expect-name", "Secure_Storage", "--expect-size", "1048576",
        "--input", g_dir_stream, NULL
    };
    CHECK(run_tool(args) == EXIT_REFUSED);
    CHECK(err_contains("REFUSED"));
    CHECK(err_contains("secure_storage"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
    CHECK(g_sacred_hit == 0);
}

static void test_refuse_offset_overlap(void)
{
    mock_reset();
    /* spans 0x3E0000..0x7E0000, covering the sacred region */
    part_set(7, "evil", 0x003E0000u, 0x00400000u, 1, 1, 131072u, 2048u);
    sysfs_sync_part(7);
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd7",
        "--expect-name", "evil", "--expect-size", "4194304",
        "--input", g_dir_stream, NULL
    };
    CHECK(run_tool(args) == EXIT_REFUSED);
    CHECK(err_contains("overlaps the sacred secure_storage region"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);

    /* exactly the sacred window under an innocent label */
    part_set(8, "weird", 0x00400000u, 0x00100000u, 1, 1, 131072u, 2048u);
    sysfs_sync_part(8);
    const char *const args2[] = {
        "--write-mtd", "--dev", "/dev/mtd8",
        "--expect-name", "weird", "--expect-size", "1048576",
        "--input", g_dir_stream, NULL
    };
    CHECK(run_tool(args2) == EXIT_REFUSED);
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
    CHECK(g_sacred_hit == 0);
}

static void test_refuse_name_mismatch(void)
{
    mock_reset();
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd3",
        "--expect-name", "uboot", "--expect-size", "16777216",
        "--input", g_dir_stream, NULL
    };
    CHECK(run_tool(args) == EXIT_REFUSED);
    CHECK(err_contains("name mismatch"));
    CHECK(out_contains("\"status\":\"refused\""));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
}

static void test_refuse_size_mismatch(void)
{
    mock_reset();
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd3",
        "--expect-name", "fit_a", "--expect-size", "12345",
        "--input", g_dir_stream, NULL
    };
    CHECK(run_tool(args) == EXIT_REFUSED);
    CHECK(err_contains("size mismatch"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
}

static void test_refuse_expect_name_sacred(void)
{
    mock_reset();
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd1",
        "--expect-name", "secure_storage", "--expect-size", "3145728",
        "--input", g_dir_stream, NULL
    };
    CHECK(run_tool(args) == EXIT_REFUSED);
    CHECK(err_contains("--expect-name refers to secure_storage"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
}

static void test_refuse_missing_expectations(void)
{
    mock_reset();
    const char *const a[] = {"--write-mtd", "--dev", "/dev/mtd1",
                             "--input", g_dir_stream, NULL};
    CHECK(run_tool(a) == EXIT_USAGE);
    const char *const b[] = {"--write-mtd", "--dev", "/dev/mtd1",
                             "--expect-name", "uboot",
                             "--input", g_dir_stream, NULL};
    CHECK(run_tool(b) == EXIT_USAGE);
    const char *const c[] = {"--ubi-init", "--dev", "/dev/mtd5",
                             "--expect-name", "ubi",
                             "--expect-size", "95420416", NULL};
    CHECK(run_tool(c) == EXIT_USAGE);
    const char *const d[] = {"--write-mtd", "--dev", "/dev/mtd1",
                             "--expect-name", "uboot", "--expect-size", "3145728",
                             "--input", g_dir_stream, "--mode", "banana", NULL};
    CHECK(run_tool(d) == EXIT_USAGE);
    const char *const e[] = {"--write-mtd", "--dev", "/dev/mtd0ro",
                             "--expect-name", "boot0", "--expect-size", "1048576",
                             "--input", g_dir_stream, NULL};
    CHECK(run_tool(e) == EXIT_USAGE);
    const char *const f[] = {"--write-mtd", "--dev", "/dev/mtd99",
                             "--expect-name", "boot0", "--expect-size", "1048576",
                             "--input", g_dir_stream, NULL};
    CHECK(run_tool(f) == EXIT_USAGE);
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
}

static void test_write_no_offset_attr(void)
{
    mock_reset();
    /* offset attribute not exposed: guard falls back to index+name+size */
    part_set(9, "misc", 0x00700000u, 0x00100000u, 1, 0, 131072u, 2048u);
    sysfs_sync_part(9);
    char path[700];
    snprintf(path, sizeof path, "%s/sys/class/mtd/mtd9/offset", g_root);
    (void)unlink(path);
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd9",
        "--expect-name", "misc", "--expect-size", "1048576",
        "--input", g_dir_blk, NULL
    };
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_erases == 8);
    CHECK(count_mismatch(0x00700000u, 0, 131072, 0x33) == 0);
    CHECK(region_is_ff(0x00700000u + 131072u, 7u * 131072u));
    CHECK(out_contains("\"verify\":\"ok\""));
    CHECK(out_contains("\"trailing_erased\":7"));
}

static void test_refuse_bad_geometry(void)
{
    mock_reset();
    part_set(10, "geom", 0x00800000u, 0x00100000u, 1, 1, 4096u, 512u);
    sysfs_sync_part(10);
    const char *const args[] = {
        "--write-mtd", "--dev", "/dev/mtd10",
        "--expect-name", "geom", "--expect-size", "1048576",
        "--input", g_dir_blk, NULL
    };
    CHECK(run_tool(args) == EXIT_REFUSED);
    CHECK(err_contains("unexpected geometry"));
    CHECK(g_erases == 0 && g_writes == 0 && g_rdwr_opens == 0);
}

/* ---- --ubi-init ---- */

static void test_ubi_init_ok(void)
{
    mock_reset();
    g_bad[300] = 1;   /* ubi local block 4 (base 296) */
    const char *const args[] = {
        "--ubi-init", "--dev", "/dev/mtd5",
        "--expect-name", "ubi", "--expect-size", "95420416",
        "--rootfs-mib", "64", "--persist-mib", "16", NULL
    };
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_sacred_hit == 0);
    CHECK(g_rdwr_opens == 1);
    CHECK(g_erases == 727);           /* 728 PEBs minus the planted bad one */
    CHECK(g_ubi_attaches == 1);
    CHECK(g_attach.ubi_num_req == -1);
    CHECK(g_attach.mtd_num == 5);
    CHECK(g_attach.vid_hdr_offset == 2048);
    CHECK(g_attach.disable_fm == 1);
    CHECK(g_attach.need_resv_pool == 0);
    CHECK(g_attach.max_beb_per1024 == 0);
    CHECK(g_mkvol_count == 2);
    CHECK(g_vols[0].used == 1);
    CHECK(g_vols[0].vol_id == 0);
    CHECK(g_vols[0].alignment == 1);
    CHECK(g_vols[0].bytes == 64LL * 1048576);
    CHECK(g_vols[0].vol_type == 3);  /* UBI_DYNAMIC_VOLUME */
    CHECK(g_vols[0].name_len == 6);
    CHECK(strcmp(g_vols[0].name, "rootfs") == 0);
    CHECK(g_vols[1].used == 1);
    CHECK(g_vols[1].vol_id == 1);
    CHECK(g_vols[1].bytes == 16LL * 1048576);
    CHECK(g_vols[1].vol_type == 3);
    CHECK(strcmp(g_vols[1].name, "persist") == 0);
    CHECK(g_vols[1].name_len == 7);
    CHECK(out_contains("\"status\":\"ok\""));
    CHECK(out_contains("\"pebs_total\":728"));
    CHECK(out_contains("\"pebs_bad\":1"));
    CHECK(out_contains("\"pebs_erased\":727"));
    CHECK(out_contains("\"leb_size\":126976"));
    CHECK(out_contains("\"usable_lebs\":712"));
    CHECK(out_contains("\"ubi_num\":0"));
    CHECK(out_contains("\"vid_hdr_offset\":2048"));
    CHECK(out_contains("\"disable_fm\":1"));
    CHECK(sacred_region_untouched());
}

static void test_ubi_init_dry_run(void)
{
    mock_reset();
    const char *const args[] = {
        "--ubi-init", "--dev", "/dev/mtd5",
        "--expect-name", "ubi", "--expect-size", "95420416",
        "--rootfs-mib", "64", "--persist-mib", "16", "--dry-run", NULL
    };
    CHECK(run_tool(args) == EXIT_OK);
    CHECK(g_erases == 0);
    CHECK(g_writes == 0);
    CHECK(g_rdwr_opens == 0);
    CHECK(g_ubi_attaches == 0 && g_mkvol_count == 0);
    CHECK(out_contains("\"dry_run\":true"));
    CHECK(out_contains("\"pebs_to_erase\":728"));
    CHECK(out_contains("\"disable_fm\":1"));
}

static void test_ubi_init_capacity_refusals(void)
{
    mock_reset();
    const char *const a[] = {
        "--ubi-init", "--dev", "/dev/mtd5",
        "--expect-name", "ubi", "--expect-size", "95420416",
        "--rootfs-mib", "80", "--persist-mib", "20", NULL
    };
    CHECK(run_tool(a) == EXIT_REFUSED);
    CHECK(err_contains("86 MiB policy"));
    CHECK(g_erases == 0 && g_rdwr_opens == 0);   /* capacity checked pre-erase */

    const char *const b[] = {
        "--ubi-init", "--dev", "/dev/mtd5",
        "--expect-name", "ubi", "--expect-size", "95420416",
        "--rootfs-mib", "86", "--persist-mib", "1", NULL
    };
    CHECK(run_tool(b) == EXIT_REFUSED);

    /* --expect-size must be exactly 95420416 for ubi-init */
    const char *const c[] = {
        "--ubi-init", "--dev", "/dev/mtd5",
        "--expect-name", "ubi", "--expect-size", "95420417",
        "--rootfs-mib", "64", "--persist-mib", "16", NULL
    };
    CHECK(run_tool(c) == EXIT_REFUSED);
    CHECK(err_contains("--ubi-init requires"));

    /* --expect-name must be exactly "ubi" for Stage-N1 ubi-init (Yocto "persist" refused) */
    const char *const d[] = {
        "--ubi-init", "--dev", "/dev/mtd5",
        "--expect-name", "rootfs", "--expect-size", "95420416",
        "--rootfs-mib", "64", "--persist-mib", "16", NULL
    };
    CHECK(run_tool(d) == EXIT_REFUSED);
    const char *const e[] = {
        "--ubi-init", "--dev", "/dev/mtd5",
        "--expect-name", "persist", "--expect-size", "95420416",
        "--rootfs-mib", "64", "--persist-mib", "16", NULL
    };
    CHECK(run_tool(e) == EXIT_REFUSED);
    CHECK(g_erases == 0 && g_writes == 0);
    CHECK(g_ubi_attaches == 0 && g_mkvol_count == 0);
}

static void test_ubi_init_zero_mib(void)
{
    mock_reset();
    const char *const a[] = {
        "--ubi-init", "--dev", "/dev/mtd5",
        "--expect-name", "ubi", "--expect-size", "95420416",
        "--rootfs-mib", "0", "--persist-mib", "16", NULL
    };
    CHECK(run_tool(a) == EXIT_USAGE);
    const char *const b[] = {
        "--ubi-init", "--dev", "/dev/mtd5",
        "--expect-name", "ubi", "--expect-size", "95420416",
        "--rootfs-mib", "16", "--persist-mib", "0", NULL
    };
    CHECK(run_tool(b) == EXIT_USAGE);
    CHECK(g_erases == 0 && g_rdwr_opens == 0);
}

/* ------------------------------------------------------------------ */
/* Setup + main.                                                       */
/* ------------------------------------------------------------------ */

static void setup(void)
{
    const char *base = "/tmp/opencode";
    char tmpl[256];
    snprintf(tmpl, sizeof tmpl, "%s/v851se-mtd-ubi-test-XXXXXX", base);
    char *dir = mkdtemp(tmpl);
    if (!dir) {
        snprintf(tmpl, sizeof tmpl, "/tmp/v851se-mtd-ubi-test-XXXXXX");
        dir = mkdtemp(tmpl);
    }
    if (!dir) {
        fprintf(stderr, "test: mkdtemp failed\n");
        exit(2);
    }
    snprintf(g_root, sizeof g_root, "%s", dir);
    sysfs_chain();

    g_flash = malloc(FLASH_BYTES);
    if (!g_flash) {
        fprintf(stderr, "test: cannot allocate %u byte flash\n", FLASH_BYTES);
        exit(2);
    }

    snprintf(g_dir_stream, sizeof g_dir_stream, "%s/stream.bin", g_root);
    snprintf(g_dir_boot0, sizeof g_dir_boot0, "%s/boot0.bin", g_root);
    snprintf(g_dir_blk, sizeof g_dir_blk, "%s/blk.bin", g_root);
    snprintf(g_dir_big, sizeof g_dir_big, "%s/big.bin", g_root);
    snprintf(g_dir_full, sizeof g_dir_full, "%s/full.bin", g_root);
    snprintf(g_dir_slice, sizeof g_dir_slice, "%s/slice.bin", g_root);
    snprintf(g_dir_mtd5, sizeof g_dir_mtd5, "%s/mtd5-full.bin", g_root);
    make_pattern_file(g_dir_stream, 300000, 0x5A);   /* 2.29 blocks: page padding */
    make_pattern_file(g_dir_boot0, 1048576, 0xA7);   /* 1 MiB packed boot0 */
    make_pattern_file(g_dir_blk, 131072, 0x33);      /* single block */
    make_pattern_file(g_dir_big, 4194304, 0x99);      /* larger than uboot */
    make_pattern_file(g_dir_full, 3145728, 0x6B);    /* full 3 MiB uboot image */
    make_pattern_file(g_dir_slice, 3L * 131072L, 0xC3); /* 3-block restore slice */
}

static void teardown(void)
{
    for (uint32_t n = 0; n < MTD_SCAN_MAX; n++)
        sysfs_remove_device(n);
    (void)unlink(g_dir_stream);
    (void)unlink(g_dir_boot0);
    (void)unlink(g_dir_blk);
    (void)unlink(g_dir_big);
    (void)unlink(g_dir_full);
    (void)unlink(g_dir_slice);
    (void)unlink(g_dir_mtd5);
    char p[1024];
    snprintf(p, sizeof p, "%s/sys/class/mtd", g_root);
    (void)rmdir(p);
    snprintf(p, sizeof p, "%s/sys/class", g_root);
    (void)rmdir(p);
    snprintf(p, sizeof p, "%s/sys", g_root);
    (void)rmdir(p);
    (void)rmdir(g_root);
}

int main(void)
{
    setup();

    test_help();
    test_list_mtd();
    test_write_stream_ok();
    test_write_stream_verify_fail();
    test_write_preserve_ok();
    test_write_preserve_wrong_size();
    test_write_preserve_slice_mtd5_bad676();
    test_write_preserve_slice_stdin();
    test_write_preserve_slice_preflight();
    test_write_preserve_slice_refusals();
    test_write_preserve_mtd5_full_bad676();
    test_write_stream_mtd5_stale_tail();
    test_preflight_all_targets_before_write();
    test_preflight_refuses_any_mismatch();
    test_write_fixed_ok();
    test_write_fixed_wrong_size();
    test_write_input_too_large();
    test_write_dry_run();
    test_refuse_mtd2_write();
    test_refuse_mtd2_ubi_init();
    test_refuse_forged_label();
    test_refuse_offset_overlap();
    test_refuse_name_mismatch();
    test_refuse_size_mismatch();
    test_refuse_expect_name_sacred();
    test_refuse_missing_expectations();
    test_write_no_offset_attr();
    test_refuse_bad_geometry();
    test_ubi_init_ok();
    test_ubi_init_dry_run();
    test_ubi_init_capacity_refusals();
    test_ubi_init_zero_mib();

    /* the mock's own defence layer must never have tripped */
    CHECK(g_sacred_hit == 0);

    teardown();
    if (g_fail) {
        printf("FAILED: %d of %d checks\n", g_fail, g_checks);
        return 1;
    }
    printf("all %d checks passed\n", g_checks);
    return 0;
}
