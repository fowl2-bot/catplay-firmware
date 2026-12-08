/*
 * Minimal USB CDC-ACM observable PID 1 for L3 RAM-only V851SE bring-up.
 *
 * Mounts proc, sysfs, devtmpfs, and configfs; configures a ConfigFS CDC-ACM
 * gadget (/dev/ttyGS0); emits bounded heartbeats and handles read-only
 * diagnostic commands (PING, STATUS, MEM, BUS, DMESG).
 *
 * Strictly RAM-only & zero-NAND: contains no references to MTD, spidev,
 * /dev/mem, or sunxi_dump, and performs zero persistent or register writes.
 * Compile with -DHOST_TEST on host to exercise against a mock root directory.
 */
#ifdef HOST_TEST
#define _POSIX_C_SOURCE 200809L
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <termios.h>
#include <unistd.h>
#else
typedef unsigned char uint8_t;
typedef unsigned short uint16_t;
typedef unsigned int uint32_t;
typedef unsigned long long uint64_t;
typedef long long int64_t;
typedef unsigned long size_t;
typedef long ssize_t;

#define NULL ((void *)0)
#define O_RDONLY   0
#define O_WRONLY   1
#define O_RDWR     2
#define O_CREAT    0x40
#define O_NOCTTY   0x100
#define O_TRUNC    0x200
#define O_NONBLOCK 0x800
#define O_DIRECTORY 0x4000

#define ENOENT 2
#define EINTR 4
#define EIO 5
#define EAGAIN 11
#define EEXIST 17

enum {
    SYS_READ = 3,
    SYS_WRITE = 4,
    SYS_OPEN = 5,
    SYS_CLOSE = 6,
    SYS_MOUNT = 21,
    SYS_MKDIR = 39,
    SYS_IOCTL = 54,
    SYS_SYMLINK = 83,
    SYS_NANOSLEEP = 162,
    SYS_GETDENTS64 = 217,
};

struct timespec {
    long tv_sec;
    long tv_nsec;
};

struct linux_dirent64 {
    uint64_t d_ino;
    int64_t d_off;
    uint16_t d_reclen;
    uint8_t d_type;
    char d_name[];
};

static long syscall1(long n, long a)
{
    register long r0 __asm__("r0") = a;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7) : "memory", "cc");
    return r0;
}

static long syscall2(long n, long a, long b)
{
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r1), "r"(r7) : "memory", "cc");
    return r0;
}

static long syscall3(long n, long a, long b, long c)
{
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc 0"
                     : "+r"(r0)
                     : "r"(r1), "r"(r2), "r"(r7)
                     : "memory", "cc");
    return r0;
}

static long syscall5(long n, long a, long b, long c, long d, long e)
{
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d;
    register long r4 __asm__("r4") = e;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc 0"
                     : "+r"(r0)
                     : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r7)
                     : "memory", "cc");
    return r0;
}

void *memcpy(void *dst, const void *src, size_t n)
{
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    for (size_t i = 0; i < n; i++)
        d[i] = s[i];
    return dst;
}

void *memset(void *dst, int c, size_t n)
{
    uint8_t *d = (uint8_t *)dst;
    for (size_t i = 0; i < n; i++)
        d[i] = (uint8_t)c;
    return dst;
}
#endif

static const char *g_root = "";
#ifdef HOST_TEST
static volatile sig_atomic_t g_stop = 0;
static void on_sigterm(int sig)
{
    (void)sig;
    g_stop = 1;
}
#endif

static long sys_open(const char *path, int flags, int mode)
{
#ifdef HOST_TEST
    int fd = open(path, flags, mode);
    return fd < 0 ? -errno : fd;
#else
    return syscall3(SYS_OPEN, (long)path, flags, mode);
#endif
}

static long sys_read(int fd, void *buf, size_t count)
{
#ifdef HOST_TEST
    ssize_t n = read(fd, buf, count);
    return n < 0 ? -errno : n;
#else
    return syscall3(SYS_READ, fd, (long)buf, (long)count);
#endif
}

static long sys_write(int fd, const void *buf, size_t count)
{
#ifdef HOST_TEST
    ssize_t n = write(fd, buf, count);
    return n < 0 ? -errno : n;
#else
    return syscall3(SYS_WRITE, fd, (long)buf, (long)count);
#endif
}

static long sys_close(int fd)
{
#ifdef HOST_TEST
    return close(fd) < 0 ? -errno : 0;
#else
    return syscall1(SYS_CLOSE, fd);
#endif
}

static long sys_mkdir(const char *path, int mode)
{
#ifdef HOST_TEST
    return mkdir(path, (mode_t)mode) < 0 ? -errno : 0;
#else
    return syscall2(SYS_MKDIR, (long)path, mode);
#endif
}

static long sys_symlink(const char *target, const char *linkpath)
{
#ifdef HOST_TEST
    return symlink(target, linkpath) < 0 ? -errno : 0;
#else
    return syscall2(SYS_SYMLINK, (long)target, (long)linkpath);
#endif
}

static void sys_sleep_ms(unsigned int ms)
{
    struct timespec ts;
    long sec = 0;
    while (ms >= 1000u) {
        sec++;
        ms -= 1000u;
    }
    ts.tv_sec = sec;
    ts.tv_nsec = (long)(ms * 1000000u);
#ifdef HOST_TEST
    nanosleep(&ts, NULL);
#else
    (void)syscall2(SYS_NANOSLEEP, (long)&ts, 0);
#endif
}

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

static size_t append_str(char *dst, size_t pos, size_t cap, const char *src)
{
    size_t i = 0;
    while (src[i] && pos + 1 < cap) {
        dst[pos++] = src[i++];
    }
    dst[pos] = '\0';
    return pos;
}

static int build_path(char *out, size_t cap, const char *rel)
{
    size_t rlen = c_strlen(g_root);
    size_t plen = c_strlen(rel);
    if (rlen + plen + 1 > cap)
        return -1;
    size_t pos = 0;
    for (size_t i = 0; i < rlen; i++)
        out[pos++] = g_root[i];
    for (size_t i = 0; i < plen; i++)
        out[pos++] = rel[i];
    out[pos] = '\0';
    return 0;
}

/* A partial stream write may be resumed; a ConfigFS attribute is a
 * single transaction and MUST NOT be retried at a partial offset. */
static int tx_failed;
static void write_all(int fd, const char *buf, size_t len)
{
    size_t off = 0;
    unsigned int retries = 0;
    if (tx_failed)
        return;
    while (off < len) {
        size_t count = len - off;
#ifdef HOST_TEST
        if (getenv("CATPLAY_DIAG_TEST_SHORT_STREAM") && count > 3)
            count = 3;
#endif
        long w;
#ifdef HOST_TEST
        if (getenv("CATPLAY_DIAG_TEST_SHORT_STREAM") && retries == 0)
            w = -EAGAIN;
        else
#endif
            w = sys_write(fd, buf + off, count);
        if (w > 0) {
            off += (size_t)w;
        } else if ((w == -EAGAIN || w == -EINTR) && retries++ < 20) {
            sys_sleep_ms(10);
        } else {
            tx_failed = 1;
            return;
        }
    }
}

static void write_text(int fd, const char *msg)
{
    write_all(fd, msg, c_strlen(msg));
}

static void say_console(const char *msg)
{
    tx_failed = 0;
    write_text(1, msg);
    tx_failed = 0;
}

static int mkdir_required(const char *rel)
{
    char path[256];
    if (build_path(path, sizeof(path), rel) < 0)
        return -1;
    return (int)sys_mkdir(path, 0755);
}

/* ConfigFS creates these container directories itself; only mock them
 * on the host. Never treat an existing gadget as ours to reconfigure. */
static int mock_container(const char *rel)
{
#ifdef HOST_TEST
    return mkdir_required(rel);
#else
    (void)rel;
    return 0;
#endif
}

static long write_sys_attr(const char *rel, const char *val)
{
    char path[256];
    if (build_path(path, sizeof(path), rel) < 0)
        return -1;
#ifdef HOST_TEST
    int flags = O_WRONLY | O_CREAT | O_TRUNC;
#else
    int flags = O_WRONLY;
#endif
    long fd = sys_open(path, flags, 0644);
    if (fd < 0)
        return fd;
    size_t len = c_strlen(val);
    long w;
    unsigned int retries = 0;
    size_t count = len;
#ifdef HOST_TEST
    const char *short_attr = getenv("CATPLAY_DIAG_TEST_SHORT_ATTR");
    if (short_attr && c_streq(short_attr, rel) && count > 0)
        count--;
#endif
    do {
        w = sys_write((int)fd, val, count);
    } while (w == -EINTR && retries++ < 20);
    long closed = sys_close((int)fd);
    if (w < 0)
        return w;
    if ((size_t)w != len || closed < 0)
        return -EIO;
    return 0;
}

static long read_small_file(const char *rel, char *out, size_t cap)
{
    char path[256];
    if (cap == 0 || build_path(path, sizeof(path), rel) < 0)
        return -1;
    long fd = sys_open(path, O_RDONLY | O_NONBLOCK, 0);
    if (fd < 0)
        return fd;
    size_t total = 0;
    while (total + 1 < cap) {
        long n = sys_read((int)fd, out + total, cap - 1 - total);
        if (n == -EINTR)
            continue;
        if (n < 0) {
            sys_close((int)fd);
            out[0] = '\0';
            return n;
        }
        if (n == 0)
            break;
        total += (size_t)n;
    }
    sys_close((int)fd);
    out[total] = '\0';
    return (long)total;
}

static void trim_trailing(char *s)
{
    size_t n = c_strlen(s);
    while (n > 0 && (s[n - 1] == '\n' || s[n - 1] == '\r' || s[n - 1] == ' ' || s[n - 1] == '\t')) {
        s[--n] = '\0';
    }
}

static int list_dir_entries(const char *rel, char *out, size_t cap, char *first_out, size_t first_cap)
{
    char path[256];
    int count = 0;
    if (out && cap > 0)
        out[0] = '\0';
    if (first_out && first_cap > 0)
        first_out[0] = '\0';
    if (build_path(path, sizeof(path), rel) < 0)
        return -1;

#ifdef HOST_TEST
    DIR *dir = opendir(path);
    if (!dir)
        return -errno;
    size_t pos = 0;
    struct dirent *ent;
    for (;;) {
        errno = 0;
        ent = readdir(dir);
        if (!ent) {
            if (errno) {
                closedir(dir);
                return -1;
            }
            break;
        }
        if (ent->d_name[0] == '.')
            continue;
        if (count == 0 && first_out && first_cap > 0) {
            if (c_strlen(ent->d_name) >= first_cap) {
                closedir(dir);
                return -1;
            }
            append_str(first_out, 0, first_cap, ent->d_name);
        }
        if (out && cap > 0) {
            if (count > 0)
                pos = append_str(out, pos, cap, " ");
            pos = append_str(out, pos, cap, ent->d_name);
        }
        count++;
    }
    closedir(dir);
    return count;
#else
    long fd = sys_open(path, O_RDONLY | O_DIRECTORY, 0);
    if (fd < 0)
        return (int)fd;
    char dbuf[1024];
    size_t pos = 0;
    for (;;) {
        long nread = syscall3(SYS_GETDENTS64, fd, (long)dbuf, sizeof(dbuf));
        if (nread == -EINTR)
            continue;
        if (nread < 0) {
            sys_close((int)fd);
            return (int)nread;
        }
        if (nread == 0)
            break;
        long bpos = 0;
        while (bpos < nread) {
            const struct linux_dirent64 *d = (const struct linux_dirent64 *)(dbuf + bpos);
            if (d->d_reclen <= __builtin_offsetof(struct linux_dirent64, d_name) || d->d_reclen > nread - bpos) {
                sys_close((int)fd);
                return -1;
            }
            const char *name = dbuf + bpos + __builtin_offsetof(struct linux_dirent64, d_name);
            if (name[0] != '.') {
                if (count == 0 && first_out && first_cap > 0) {
                    if (c_strlen(name) >= first_cap) {
                        sys_close((int)fd);
                        return -1;
                    }
                    append_str(first_out, 0, first_cap, name);
                }
                if (out && cap > 0) {
                    if (count > 0)
                        pos = append_str(out, pos, cap, " ");
                    pos = append_str(out, pos, cap, name);
                }
                count++;
            }
            bpos += d->d_reclen;
        }
    }
    sys_close((int)fd);
    return count;
#endif
}

static int mount_virtual_filesystems(void)
{
#ifndef HOST_TEST
    if (syscall5(SYS_MOUNT, (long)"proc", (long)"/proc", (long)"proc", 0, 0) < 0 ||
        syscall5(SYS_MOUNT, (long)"sysfs", (long)"/sys", (long)"sysfs", 0, 0) < 0 ||
        syscall5(SYS_MOUNT, (long)"devtmpfs", (long)"/dev", (long)"devtmpfs", 0, 0) < 0 ||
        syscall5(SYS_MOUNT, (long)"configfs", (long)"/sys/kernel/config", (long)"configfs", 0, 0) < 0)
        return -1;
#endif
    return 0;
}

static int setup_usb_acm_gadget(char *udc_name, size_t udc_cap)
{
    char link_path[256];
    int found = 0;
    for (int attempt = 0; attempt < 50; attempt++) {
#ifdef HOST_TEST
        if (g_stop)
            return -1;
#endif
        int n = list_dir_entries("/sys/class/udc", NULL, 0, udc_name, udc_cap);
        if (n > 1)
            return -1;
        if (n == 1 && udc_name[0] != '\0') {
            found = 1;
            break;
        }
        sys_sleep_ms(100);
    }
    if (!found) {
        udc_name[0] = '\0';
        return -1;
    }
    for (size_t i = 0; udc_name[i]; i++) {
        char ch = udc_name[i];
        if (!((ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z') ||
              (ch >= '0' && ch <= '9') || ch == '.' || ch == '_' || ch == '-'))
            return -1;
    }

    if (mkdir_required("/sys/kernel/config/usb_gadget/catplay_diag") < 0)
        return -1;
    if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/idVendor", "0x1d6b\n") < 0)
        return -1;
    if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/idProduct", "0x0104\n") < 0)
        return -1;
    if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/bcdDevice", "0x0100\n") < 0)
        return -1;
    if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/bcdUSB", "0x0200\n") < 0)
        return -1;

    if (mock_container("/sys/kernel/config/usb_gadget/catplay_diag/strings") < 0)
        return -1;
    if (mkdir_required("/sys/kernel/config/usb_gadget/catplay_diag/strings/0x409") < 0)
        return -1;
    if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/strings/0x409/manufacturer", "CatPlay\n") < 0)
        return -1;
    if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/strings/0x409/product", "V851SE RAM Diag 7.2.13-c2a\n") < 0)
        return -1;
    if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/strings/0x409/serialnumber", "RAM-ONLY-NO-FLASH\n") < 0)
        return -1;

    if (mock_container("/sys/kernel/config/usb_gadget/catplay_diag/functions") < 0)
        return -1;
    if (mkdir_required("/sys/kernel/config/usb_gadget/catplay_diag/functions/acm.usb0") < 0)
        return -1;

    if (mock_container("/sys/kernel/config/usb_gadget/catplay_diag/configs") < 0)
        return -1;
    if (mkdir_required("/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1") < 0)
        return -1;
    if (mock_container("/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/strings") < 0)
        return -1;
    if (mkdir_required("/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/strings/0x409") < 0)
        return -1;
    if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/strings/0x409/configuration", "CDC-ACM Diag\n") < 0)
        return -1;
    if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/MaxPower", "200\n") < 0)
        return -1;

    if (build_path(link_path, sizeof(link_path), "/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/acm.usb0") < 0 ||
        sys_symlink("../../functions/acm.usb0", link_path) < 0)
        return -1;

    char udc_val[128];
    size_t pos = append_str(udc_val, 0, sizeof(udc_val), udc_name);
    append_str(udc_val, pos, sizeof(udc_val), "\n");
    if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/UDC", udc_val) < 0) {
        /* The gadget was freshly created above. A failed bind transaction
         * may have reached the kernel before a close/short-write error.
         * Best-effort unbind our own gadget; never advertise readiness. */
        (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/UDC", "\n");
        return -1;
    }

    return 0;
}

static void emit_status(int out_fd, const char *udc_name)
{
    char ver[256];
    char uptime[128];
    char state[64];
    char state_rel[128];
    char reply[768];

    if (read_small_file("/proc/version", ver, sizeof(ver)) <= 0)
        append_str(ver, 0, sizeof(ver), "unavailable");
    trim_trailing(ver);

    if (read_small_file("/proc/uptime", uptime, sizeof(uptime)) <= 0)
        append_str(uptime, 0, sizeof(uptime), "unavailable");
    trim_trailing(uptime);

    size_t sr = append_str(state_rel, 0, sizeof(state_rel), "/sys/class/udc/");
    sr = append_str(state_rel, sr, sizeof(state_rel), udc_name);
    append_str(state_rel, sr, sizeof(state_rel), "/state");
    if (read_small_file(state_rel, state, sizeof(state)) <= 0)
        append_str(state, 0, sizeof(state), "unknown");
    trim_trailing(state);

    size_t p = 0;
    p = append_str(reply, p, sizeof(reply), "STATUS udc=");
    p = append_str(reply, p, sizeof(reply), udc_name);
    p = append_str(reply, p, sizeof(reply), " udc_state=");
    p = append_str(reply, p, sizeof(reply), state);
    p = append_str(reply, p, sizeof(reply), " zero_nand=1 uptime=\"");
    p = append_str(reply, p, sizeof(reply), uptime);
    p = append_str(reply, p, sizeof(reply), "\" version=\"");
    p = append_str(reply, p, sizeof(reply), ver);
    p = append_str(reply, p, sizeof(reply), "\"\n");
    write_all(out_fd, reply, p);
}

static void emit_mem(int out_fd)
{
    char mem[512];
    long n = read_small_file("/proc/meminfo", mem, sizeof(mem));
    write_text(out_fd, "MEM_BEGIN\n");
    if (n > 0) {
        write_all(out_fd, mem, (size_t)n);
        if (mem[n - 1] != '\n')
            write_text(out_fd, "\n");
    }
    write_text(out_fd, "MEM_END\n");
}

static void emit_bus(int out_fd)
{
    char list[256];
    char line[320];
    static const char *const buses[] = {
        "/sys/class/udc",
        "/sys/bus/mmc/devices",
        "/sys/bus/sdio/devices",
        "/sys/bus/i2c/devices",
    };
    write_text(out_fd, "BUS_BEGIN\n");
    for (size_t i = 0; i < sizeof(buses) / sizeof(buses[0]); i++) {
        int cnt = list_dir_entries(buses[i], list, sizeof(list), NULL, 0);
        size_t p = 0;
        p = append_str(line, p, sizeof(line), buses[i]);
        p = append_str(line, p, sizeof(line), ": ");
        p = append_str(line, p, sizeof(line), cnt > 0 ? list : "(none)");
        p = append_str(line, p, sizeof(line), "\n");
        write_all(out_fd, line, p);
    }
    write_text(out_fd, "BUS_END\n");
}

static void emit_dmesg(int out_fd)
{
    char path[256];
    char kbuf[512];
    write_text(out_fd, "DMESG_BEGIN\n");
    if (build_path(path, sizeof(path), "/dev/kmsg") == 0) {
        long fd = sys_open(path, O_RDONLY | O_NONBLOCK, 0);
        if (fd >= 0) {
            size_t total = 0;
            for (int lines = 0; lines < 16 && total < 4096; lines++) {
                long n = sys_read((int)fd, kbuf, sizeof(kbuf) - 1);
                if (n <= 0)
                    break;
                kbuf[n] = '\0';
                write_all(out_fd, kbuf, (size_t)n);
                if (kbuf[n - 1] != '\n')
                    write_text(out_fd, "\n");
                total += (size_t)n;
            }
            sys_close((int)fd);
        }
    }
    write_text(out_fd, "DMESG_END\n");
}

#if defined(CEDRUS_DIAG) && !defined(HOST_TEST)
#include "cedrus_diag_commands.h"
#endif

static void handle_command(int out_fd, char *cmd, const char *udc_name)
{
    trim_trailing(cmd);
    if (cmd[0] == '\0')
        return;
#if defined(CEDRUS_DIAG) && !defined(HOST_TEST)
    if (cedrus_command(out_fd, cmd)) return;
#endif
    if (c_streq(cmd, "PING")) {
        write_text(out_fd, "PONG catplay-v851se-ram-diag\n");
    } else if (c_streq(cmd, "STATUS")) {
        emit_status(out_fd, udc_name);
    } else if (c_streq(cmd, "MEM")) {
        emit_mem(out_fd);
    } else if (c_streq(cmd, "BUS")) {
        emit_bus(out_fd);
    } else if (c_streq(cmd, "DMESG")) {
        emit_dmesg(out_fd);
    } else {
        write_text(out_fd, "ERR unknown_cmd; commands: PING STATUS MEM BUS DMESG\n");
    }
}

/* ARM kernel UAPI termios (asm-generic termbits.h, ioctls.h).
 * Avoid the libc termios layout on the freestanding build. */
static int configure_tty(int fd)
{
#ifdef HOST_TEST
    struct termios t;
    if (tcgetattr(fd, &t) < 0)
        return -1;
    t.c_iflag = t.c_oflag = t.c_lflag = 0;
    t.c_cflag = (t.c_cflag & ~(CSIZE | PARENB | CSTOPB)) | CS8 | CREAD | CLOCAL;
    t.c_cc[VMIN] = 1;
    t.c_cc[VTIME] = 0;
    return tcsetattr(fd, TCSANOW, &t);
#else
    struct {
        uint32_t iflag, oflag, cflag, lflag;
        uint8_t line, cc[19];
    } t;
    _Static_assert(sizeof(t) == 36, "ARM termios UAPI layout");
    if (syscall3(SYS_IOCTL, fd, 0x5401, (long)&t) < 0)
        return -1;
    t.iflag = t.oflag = t.lflag = 0;
    t.cflag = (t.cflag & ~(0x30u | 0x100u | 0x40u)) | 0x30u | 0x80u | 0x800u;
    t.cc[6] = 1;
    t.cc[5] = 0;
    return (int)syscall3(SYS_IOCTL, fd, 0x5402, (long)&t);
#endif
}

static int open_tty_gs0(void)
{
    char path[256];
    if (build_path(path, sizeof(path), "/dev/ttyGS0") < 0)
        return -1;
    for (int i = 0; i < 30; i++) {
        long fd = sys_open(path, O_RDWR | O_NOCTTY | O_NONBLOCK, 0);
        if (fd >= 0) {
            if (configure_tty((int)fd) == 0)
                return (int)fd;
            sys_close((int)fd);
        }
        sys_sleep_ms(100);
    }
    return -1;
}

static void run_diag_pid1(void)
{
    char udc_name[96];
    char line[128];
    size_t line_len = 0;
    int discard_line = 0;

    say_console("CATPLAY USB-DIAG INIT: mounting virtual filesystems (zero NAND)\n");
    if (mount_virtual_filesystems() < 0 || setup_usb_acm_gadget(udc_name, sizeof(udc_name)) < 0) {
        say_console("CATPLAY USB-DIAG INIT: mount or gadget setup failed; sleeping safely\n");
#ifdef HOST_TEST
        return;
#else
        for (;;)
            sys_sleep_ms(1000);
#endif
    }

    say_console("CATPLAY USB-DIAG INIT: CDC-ACM bound to UDC ");
    say_console(udc_name);
    say_console("\n");

    int tty_fd = open_tty_gs0();
    if (tty_fd >= 0) {
        tx_failed = 0;
        write_text(tty_fd, "CATPLAY_USB_DIAG ready zero_nand=1\n");
        emit_status(tty_fd, udc_name);
    }

    unsigned int tick = 0;
    unsigned int hb_ticks = 0;
#ifdef HOST_TEST
    unsigned int max_loops = 0;
    const char *env_max = getenv("CATPLAY_DIAG_MAX_LOOPS");
    if (env_max && *env_max)
        max_loops = (unsigned int)strtoul(env_max, NULL, 10);
#endif

    for (;;) {
#ifdef HOST_TEST
        if (g_stop)
            break;
        if (max_loops > 0 && tick >= max_loops)
            break;
#endif
        if (tty_fd >= 0 && tx_failed) {
            sys_close(tty_fd);
            tty_fd = -1;
            line_len = 0;
            discard_line = 0;
        }
        if (tty_fd < 0) {
            tx_failed = 0;
            tty_fd = open_tty_gs0();
            if (tty_fd >= 0) {
                write_text(tty_fd, "\nCATPLAY_USB_DIAG reattached\n");
            }
        }
        if (tty_fd >= 0) {
            char rbuf[64];
            long n = sys_read(tty_fd, rbuf, sizeof(rbuf));
            if (n > 0) {
                for (long i = 0; i < n; i++) {
                    char ch = rbuf[i];
                    if (ch == '\r')
                        continue;
                    if (ch == '\n') {
                        if (discard_line)
                            write_text(tty_fd, "ERR invalid_line\n");
                        else {
                            line[line_len] = '\0';
                            handle_command(tty_fd, line, udc_name);
                        }
                        line_len = 0;
                        discard_line = 0;
                        if (tx_failed)
                            break;
                    } else if (ch < 32 || ch > 126 || line_len + 1 >= sizeof(line)) {
                        discard_line = 1;
                    } else if (!discard_line) {
                        line[line_len++] = ch;
                    }
                }
            } else if (n == 0 || (n < 0 && n != -EAGAIN && n != -EINTR)) {
                sys_close(tty_fd);
                tty_fd = -1;
                line_len = 0;
                discard_line = 0;
            }
            hb_ticks++;
            if (hb_ticks >= 20u && tty_fd >= 0) {
                char uptime[96];
                char hb[160];
                hb_ticks = 0;
                if (read_small_file("/proc/uptime", uptime, sizeof(uptime)) <= 0)
                    append_str(uptime, 0, sizeof(uptime), "0");
                trim_trailing(uptime);
                size_t p = 0;
                p = append_str(hb, p, sizeof(hb), "HEARTBEAT uptime=\"");
                p = append_str(hb, p, sizeof(hb), uptime);
                p = append_str(hb, p, sizeof(hb), "\"\n");
                write_all(tty_fd, hb, p);
            }
        }
        tick++;
        sys_sleep_ms(50);
    }

    if (tty_fd >= 0)
        sys_close(tty_fd);
}

#ifdef HOST_TEST
int main(void)
{
    const char *root = getenv("CATPLAY_DIAG_ROOT");
    if (root && *root)
        g_root = root;
    signal(SIGTERM, on_sigterm);
    signal(SIGINT, on_sigterm);
    run_diag_pid1();
    return 0;
}
#else
__attribute__((noreturn, used))
void _start(void)
{
    run_diag_pid1();
    for (;;)
        sys_sleep_ms(1000);
}
#endif
