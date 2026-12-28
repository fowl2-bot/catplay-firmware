/*
 * Stage-N1 PID 1 for the V851SE, derived from L3b's CDC-ACM/NCM debugger.
 * The host may enumerate the ACM port as COM4. Keep the debugger in PID 1
 * while a child attaches and mounts NAND or starts the TCP stage receiver.
 * Compile with -DHOST_TEST to exercise the serial protocol with a mock root.
 */
#ifndef CATPLAY_RAM_FLASHER
#define CATPLAY_RAM_FLASHER 0
#endif

#if CATPLAY_RAM_FLASHER
/* Flashing/erase commands run synchronously under SH and can take minutes. */
#define SH_TIMEOUT_MS 300000u
#define SH_TIMEOUT_LABEL "[TIMEOUT 300s]\n"
#else
#define SH_TIMEOUT_MS 30000u
#define SH_TIMEOUT_LABEL "[TIMEOUT 30s]\n"
#endif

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
#include <sys/wait.h>
#include <termios.h>
#include <time.h>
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
#define O_RDONLY    0
#define O_WRONLY    1
#define O_RDWR      2
#define O_CREAT     0x40
#define O_NOCTTY    0x100
#define O_TRUNC     0x200
#define O_APPEND    0x400
#define O_NONBLOCK  0x800
#define O_DIRECTORY 0x4000
#define O_CLOEXEC   0x80000
#define O_PATH      0x200000
#define F_SETFL     4

#define ENOENT 2
#define EINTR  4
#define EIO    5
#define EAGAIN 11
#define EBUSY  16
#define EEXIST 17

#define WNOHANG 1
#define SIGKILL 9

#define LINUX_REBOOT_MAGIC1       0xfee1deadL
#define LINUX_REBOOT_MAGIC2       672274793L
#define LINUX_REBOOT_CMD_RESTART  0x01234567L
#define LINUX_REBOOT_CMD_RESTART2 0xA1B2C3D4L

enum {
    SYS_EXIT      = 1,
    SYS_FORK      = 2,
    SYS_READ      = 3,
    SYS_WRITE     = 4,
    SYS_OPEN      = 5,
    SYS_CLOSE     = 6,
    SYS_UNLINK    = 10,
    SYS_EXECVE    = 11,
    SYS_LSEEK     = 19,
    SYS_MOUNT     = 21,
    SYS_SYNC      = 36,
    SYS_KILL      = 37,
    SYS_MKDIR     = 39,
    SYS_RMDIR     = 40,
    SYS_IOCTL     = 54,
    SYS_FCNTL     = 55,
    SYS_DUP2      = 63,
    SYS_SYMLINK   = 83,
    SYS_REBOOT    = 88,
    SYS_WAIT4     = 114,
    SYS_NANOSLEEP = 162,
    SYS_GETDENTS6 = 217,
    SYS_PIPE2     = 359,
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

static long syscall0(long n)
{
    register long r0 __asm__("r0");
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc 0" : "=r"(r0) : "r"(r7) : "memory", "cc");
    return r0;
}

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

static long syscall4(long n, long a, long b, long c, long d)
{
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc 0"
                     : "+r"(r0)
                     : "r"(r1), "r"(r2), "r"(r3), "r"(r7)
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
static int g_ncm_active = 0;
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

static long sys_rmdir(const char *path)
{
#ifdef HOST_TEST
    return rmdir(path) < 0 ? -errno : 0;
#else
    return syscall1(SYS_RMDIR, (long)path);
#endif
}

static long sys_unlink(const char *path)
{
#ifdef HOST_TEST
    return unlink(path) < 0 ? -errno : 0;
#else
    return syscall1(SYS_UNLINK, (long)path);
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

static void reap_children(void)
{
#ifdef HOST_TEST
    while (waitpid(-1, NULL, WNOHANG) > 0) {}
#else
    while (syscall4(SYS_WAIT4, -1, 0, WNOHANG, 0) > 0) {}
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

static size_t append_str(char *dst, size_t pos, size_t cap, const char *src)
{
    size_t i = 0;
    while (src[i] && pos + 1 < cap) {
        dst[pos++] = src[i++];
    }
    dst[pos] = '\0';
    return pos;
}

static size_t append_int(char *dst, size_t pos, size_t cap, int val)
{
    char rev[16];
    unsigned int u;
    if (val < 0) {
        if (pos + 1 < cap)
            dst[pos++] = '-';
        u = (unsigned int)(-(val + 1)) + 1u;
    } else {
        u = (unsigned int)val;
    }
    size_t n = 0;
    if (u == 0) {
        rev[n++] = '0';
    } else {
        while (u > 0 && n < sizeof(rev)) {
            unsigned int q = 0;
            while (u >= 10u) {
                u -= 10u;
                q++;
            }
            rev[n++] = (char)('0' + u);
            u = q;
        }
    }
    while (n > 0 && pos + 1 < cap) {
        dst[pos++] = rev[--n];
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

static int tx_failed;
static void write_all(int fd, const char *buf, size_t len)
{
    size_t off = 0;
    unsigned int retries = 0;
    if (tx_failed)
        return;
    while (off < len) {
        long w = sys_write(fd, buf + off, len - off);
        if (w > 0) {
            off += (size_t)w;
        } else if ((w == -EAGAIN || w == -EINTR) && retries++ < 40) {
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

/*
 * CATPLAY_RAM_FLASHER only: U-Boot proper's FEL guard arms the 16 s sun20i
 * watchdog and sets RTC GP2 before handoff. The RAM flasher PID 1 owns the
 * device while it is the active environment, so feed /dev/watchdog0 from the
 * healthy PID 1 loop (including while an SH child runs). GP2 is deliberately
 * left armed: if PID 1 or the kernel hangs, the watchdog reset re-enters the
 * installed GP2-only Boot0 FEL path. Never open the watchdog in normal
 * Stage-N1 boot; product userspace owns it there.
 */
#if CATPLAY_RAM_FLASHER && !defined(HOST_TEST)
static long g_flasher_wdt_fd = -1;
static int g_flasher_wdt_fail_logged;

static void flasher_watchdog_feed(void)
{
    static const char token = '1';
    if (g_flasher_wdt_fd < 0) {
        g_flasher_wdt_fd = sys_open("/dev/watchdog0", O_WRONLY | O_CLOEXEC, 0);
        if (g_flasher_wdt_fd < 0)
            g_flasher_wdt_fd = sys_open("/dev/watchdog", O_WRONLY | O_CLOEXEC, 0);
        if (g_flasher_wdt_fd < 0) {
            if (!g_flasher_wdt_fail_logged) {
                g_flasher_wdt_fail_logged = 1;
                say_console("RAM flasher: cannot open /dev/watchdog0; 16s U-Boot WDT will reset to FEL\n");
            }
            return;
        }
    }
    (void)sys_write((int)g_flasher_wdt_fd, &token, 1);
}
#else
static void flasher_watchdog_feed(void) {}
#endif

static void mkdir_ignore_exists(const char *rel)
{
    char path[256];
    if (build_path(path, sizeof(path), rel) == 0)
        (void)sys_mkdir(path, 0755);
}

static int mkdir_required(const char *rel)
{
    char path[256];
    if (build_path(path, sizeof(path), rel) < 0)
        return -1;
    return (int)sys_mkdir(path, 0755);
}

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
    do {
        w = sys_write((int)fd, val, len);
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
        long nread = syscall3(SYS_GETDENTS6, fd, (long)dbuf, sizeof(dbuf));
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

static int mount_one(const char *src, const char *target, const char *fstype)
{
#ifndef HOST_TEST
    long r = syscall5(SYS_MOUNT, (long)src, (long)target, (long)fstype, 0, 0);
    if (r < 0 && r != -EBUSY)
        return -1;
#else
    (void)src;
    (void)target;
    (void)fstype;
#endif
    return 0;
}

static int mount_virtual_filesystems(void)
{
    if (mount_one("proc", "/proc", "proc") < 0 ||
        mount_one("sysfs", "/sys", "sysfs") < 0 ||
        mount_one("devtmpfs", "/dev", "devtmpfs") < 0)
        return -1;
    mkdir_ignore_exists("/dev/pts");
    (void)mount_one("devpts", "/dev/pts", "devpts");
    if (mount_one("configfs", "/sys/kernel/config", "configfs") < 0)
        return -1;

    mkdir_ignore_exists("/tmp");
    mkdir_ignore_exists("/run");
    mkdir_ignore_exists("/var");
    mkdir_ignore_exists("/var/log");
    mkdir_ignore_exists("/var/run");
    mkdir_ignore_exists("/lib");
    mkdir_ignore_exists("/lib/modules");
    mkdir_ignore_exists("/lib/modules/7.2.13-c2a");
    mkdir_ignore_exists("/lib/firmware");
    mkdir_ignore_exists("/lib/firmware/aic8800_fw");
    mkdir_ignore_exists("/lib/firmware/aic8800_fw/SDIO");
    mkdir_ignore_exists("/lib/firmware/aic8800_fw/SDIO/aic8800D80");
    mkdir_ignore_exists("/usr");
    mkdir_ignore_exists("/usr/bin");
    mkdir_ignore_exists("/usr/lib");
    mkdir_ignore_exists("/etc");
    mkdir_ignore_exists("/root");
    mkdir_ignore_exists("/bin");
    mkdir_ignore_exists("/opt");
    mkdir_ignore_exists("/mnt");
    mkdir_ignore_exists("/mnt/rootfs");
    mkdir_ignore_exists("/mnt/persist");
    mkdir_ignore_exists("/mnt/runtime");
    return 0;
}

static void cleanup_ncm_fallback(void)
{
    char ncm_link[256];
    char ncm_func[256];
    char os_link[256];
    (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/UDC", "\n");
    if (build_path(os_link, sizeof(os_link), "/sys/kernel/config/usb_gadget/catplay_diag/os_desc/c.1") == 0)
        (void)sys_unlink(os_link);
    (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/os_desc/use", "0\n");
    if (build_path(ncm_link, sizeof(ncm_link), "/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/ncm.usb0") == 0)
        (void)sys_unlink(ncm_link);
    if (build_path(ncm_func, sizeof(ncm_func), "/sys/kernel/config/usb_gadget/catplay_diag/functions/ncm.usb0") == 0)
        (void)sys_rmdir(ncm_func);
}

static int setup_usb_gadget(char *udc_name, size_t udc_cap)
{
    char acm_func[256];
    char acm_link[256];
    char ncm_func[256];
    char ncm_link[256];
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
    if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/idVendor", "0x1d6b\n") < 0 ||
        write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/idProduct", "0x0104\n") < 0 ||
        write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/bcdDevice", "0x0201\n") < 0 ||
        write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/bcdUSB", "0x0200\n") < 0 ||
        write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/bDeviceClass", "0xEF\n") < 0 ||
        write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/bDeviceSubClass", "0x02\n") < 0 ||
        write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/bDeviceProtocol", "0x01\n") < 0)
        return -1;

    if (mock_container("/sys/kernel/config/usb_gadget/catplay_diag/strings") < 0 ||
        mkdir_required("/sys/kernel/config/usb_gadget/catplay_diag/strings/0x409") < 0 ||
        write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/strings/0x409/manufacturer", "CatPlay\n") < 0 ||
        write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/strings/0x409/product", "V851SE Stage-N1 Composite 7.2.13-c2a\n") < 0 ||
        write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/strings/0x409/serialnumber", "RAM-ONLY-L3B\n") < 0)
        return -1;

    if (mock_container("/sys/kernel/config/usb_gadget/catplay_diag/functions") < 0 ||
        mkdir_required("/sys/kernel/config/usb_gadget/catplay_diag/functions/acm.usb0") < 0)
        return -1;

    if (mock_container("/sys/kernel/config/usb_gadget/catplay_diag/configs") < 0 ||
        mkdir_required("/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1") < 0 ||
        mock_container("/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/strings") < 0 ||
        mkdir_required("/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/strings/0x409") < 0 ||
        write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/strings/0x409/configuration", "CDC-ACM+NCM\n") < 0 ||
        write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/MaxPower", "250\n") < 0)
        return -1;

    if (build_path(acm_func, sizeof(acm_func), "/sys/kernel/config/usb_gadget/catplay_diag/functions/acm.usb0") < 0 ||
        build_path(acm_link, sizeof(acm_link), "/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/acm.usb0") < 0 ||
        sys_symlink(acm_func, acm_link) < 0)
        return -1;

    char udc_val[128];
    size_t pos = append_str(udc_val, 0, sizeof(udc_val), udc_name);
    append_str(udc_val, pos, sizeof(udc_val), "\n");

    int ncm_ok = 0;
#ifdef HOST_TEST
    if (!getenv("CATPLAY_TEST_FAIL_NCM") &&
        mkdir_required("/sys/kernel/config/usb_gadget/catplay_diag/functions/ncm.usb0") == 0) {
#else
    if (mkdir_required("/sys/kernel/config/usb_gadget/catplay_diag/functions/ncm.usb0") == 0) {
#endif
        (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/functions/ncm.usb0/dev_addr", "02:56:85:1e:00:02\n");
        (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/functions/ncm.usb0/host_addr", "02:56:85:1e:00:01\n");
        (void)mock_container("/sys/kernel/config/usb_gadget/catplay_diag/os_desc");
        (void)mock_container("/sys/kernel/config/usb_gadget/catplay_diag/functions/ncm.usb0/os_desc");
        (void)mock_container("/sys/kernel/config/usb_gadget/catplay_diag/functions/ncm.usb0/os_desc/interface.ncm");
        (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/os_desc/use", "1\n");
        (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/os_desc/b_vendor_code", "0xcd\n");
        (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/os_desc/qw_sign", "MSFT100\n");
        (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/functions/ncm.usb0/os_desc/interface.ncm/compatible_id", "WINNCM\n");
        char cfg_dir[256];
        char os_link[256];
        if (build_path(cfg_dir, sizeof(cfg_dir), "/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1") == 0 &&
            build_path(os_link, sizeof(os_link), "/sys/kernel/config/usb_gadget/catplay_diag/os_desc/c.1") == 0) {
            (void)sys_symlink(cfg_dir, os_link);
        }
        if (build_path(ncm_func, sizeof(ncm_func), "/sys/kernel/config/usb_gadget/catplay_diag/functions/ncm.usb0") == 0 &&
            build_path(ncm_link, sizeof(ncm_link), "/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/ncm.usb0") == 0 &&
            sys_symlink(ncm_func, ncm_link) == 0) {
            if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/UDC", udc_val) == 0) {
                ncm_ok = 1;
            }
        }
    }

    if (ncm_ok) {
        g_ncm_active = 1;
        return 0;
    }

    /* Fail-safe fallback: drop NCM and bind CDC-ACM alone. */
    g_ncm_active = 0;
    cleanup_ncm_fallback();
    (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/bDeviceClass", "0x02\n");
    (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/bDeviceSubClass", "0x00\n");
    (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/bDeviceProtocol", "0x00\n");
    if (write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/UDC", udc_val) < 0) {
        (void)write_sys_attr("/sys/kernel/config/usb_gadget/catplay_diag/UDC", "\n");
        return -1;
    }
    return 0;
}

/* Check the directory entry without opening a driver or changing its state. */
static int path_presence(const char *rel)
{
    char path[256];
    if (build_path(path, sizeof(path), rel) < 0)
        return -1;
#ifdef HOST_TEST
    struct stat st;
    long rc = stat(path, &st) == 0 ? 0 : -errno;
#else
    long rc = sys_open(path, O_PATH | O_CLOEXEC, 0);
    if (rc >= 0)
        sys_close((int)rc);
#endif
    return rc >= 0 ? 1 : (rc == -ENOENT ? 0 : -1);
}

static const char *presence_text(int present)
{
    return present < 0 ? "unknown" : (present ? "1" : "0");
}

static const char *zero_nand(void)
{
    int present = path_presence("/dev/mtd0");
    return presence_text(present < 0 ? present : !present);
}

static size_t indexed_path(char *dst, size_t cap, const char *prefix, int index)
{
    return append_int(dst, append_str(dst, 0, cap, prefix), cap, index);
}

static void emit_watchdogs(int fd)
{
    char path[128];
    char bootstatus[48];
    char state[48];
    char boot_policy[48];

    if (read_small_file("/sys/module/watchdog/parameters/handle_boot_enabled",
                        boot_policy, sizeof(boot_policy)) <= 0)
        append_str(boot_policy, 0, sizeof(boot_policy), "unknown");
    trim_trailing(boot_policy);
    write_text(fd, "WDT handle_boot_enabled=");
    write_text(fd, boot_policy);
    write_text(fd, "\n");
    write_text(fd, "WDT /dev/watchdog=");
    write_text(fd, presence_text(path_presence("/dev/watchdog")));
    write_text(fd, "\n");
    for (int i = 0; i < 32; i++) {
        indexed_path(path, sizeof(path), "/dev/watchdog", i);
        int present = path_presence(path);
        if (i > 0 && present == 0)
            continue;
        write_text(fd, "WDT ");
        write_text(fd, path);
        write_text(fd, "=");
        write_text(fd, presence_text(present));
        size_t pos = indexed_path(path, sizeof(path), "/sys/class/watchdog/watchdog", i);
        append_str(path, pos, sizeof(path), "/bootstatus");
        if (read_small_file(path, bootstatus, sizeof(bootstatus)) <= 0)
            append_str(bootstatus, 0, sizeof(bootstatus), "unknown");
        trim_trailing(bootstatus);
        append_str(path, pos, sizeof(path), "/state");
        if (read_small_file(path, state, sizeof(state)) <= 0)
            append_str(state, 0, sizeof(state), "unknown");
        trim_trailing(state);
        write_text(fd, " bootstatus=");
        write_text(fd, bootstatus);
        write_text(fd, " state=");
        write_text(fd, state);
        write_text(fd, "\n");
    }
    write_text(fd, "WDT_END\n");
}

#ifndef HOST_TEST
/* Linux ARM UAPI from mtd-abi.h and ubi-user.h. */
#define MEMGETINFO      0x80204d01
#define MEMGETBADBLOCK  0x40084d0b
#define UBI_IOCATT      0x40186f40
#define UBI_IOCVOLCRBLK 0x40804f07
#define UBI_BYTES       0x05b00000u
#define UBI_OFFSET      0x02500000u
#define UBI_LAYOUT_ID   0x7fffefffu
#define MS_RDONLY       1
#define MS_NOSUID       2
#define MS_NODEV        4
#define O_NOFOLLOW       0x8000

struct mtd_info {
    uint8_t type;
    uint32_t flags, size, erasesize, writesize, oobsize;
    uint64_t padding;
};

struct ubi_attach_req {
    int ubi_num, mtd_num, vid_hdr_offset;
    unsigned short max_beb_per1024;
    uint8_t disable_fm, padding[9];
};

_Static_assert(sizeof(struct mtd_info) == 32, "ARM MEMGETINFO ABI");
_Static_assert(sizeof(struct ubi_attach_req) == 24, "ARM UBI_IOCATT ABI");

static int read_attr(const char *prefix, int index, const char *attr, char *buf, size_t cap)
{
    char path[128];
    size_t pos = indexed_path(path, sizeof(path), prefix, index);
    append_str(path, pos, sizeof(path), attr);
    if (read_small_file(path, buf, cap) <= 0)
        return 0;
    trim_trailing(buf);
    return 1;
}

static int find_ubi_mtd(void)
{
    int found = -1;
    char val[64];
    char offset[32];
    append_int(offset, 0, sizeof(offset), UBI_OFFSET);
    for (int i = 0; i < 32; i++) {
        if (!read_attr("/sys/class/mtd/mtd", i, "/name", val, sizeof(val)) ||
            !c_streq(val, "ubi"))
            continue;
        if (found >= 0 ||
            !read_attr("/sys/class/mtd/mtd", i, "/offset", val, sizeof(val)) ||
            !c_streq(val, offset))
            return -1;
        found = i;
    }
    return found;
}

static uint32_t read_be32(const uint8_t *buf)
{
    return ((uint32_t)buf[0] << 24) | ((uint32_t)buf[1] << 16) |
           ((uint32_t)buf[2] << 8) | buf[3];
}

static int valid_ubi_header(const uint8_t *buf, uint32_t magic)
{
    if (read_be32(buf) != magic || buf[4] != 1)
        return 0;
    uint32_t crc = 0xffffffffu;
    for (int i = 0; i < 60; i++) {
        crc ^= buf[i];
        for (int bit = 0; bit < 8; bit++)
            crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1)));
    }
    return crc == read_be32(buf + 60);
}

static int read_at(int fd, uint32_t offset, uint8_t *buf, size_t size)
{
    return syscall3(SYS_LSEEK, fd, offset, 0) == (long)offset &&
           sys_read(fd, buf, size) == (long)size;
}

/* UBI attach can initialize a blank partition. Require an existing layout
 * volume header first, scanning good blocks without opening MTD for writing. */
static int ubi_layout_vid_offset(int fd, const struct mtd_info *info)
{
    uint8_t ec[64], vid[64];
    if (info->size != UBI_BYTES ||
        (info->erasesize != 0x20000u && info->erasesize != 0x40000u))
        return 0;
    for (uint32_t pos = 0; pos < info->size; pos += info->erasesize) {
        uint64_t block = pos;
        if (syscall3(SYS_IOCTL, fd, MEMGETBADBLOCK, (long)&block) != 0 ||
            !read_at(fd, pos, ec, sizeof(ec)) || !valid_ubi_header(ec, 0x55424923u))
            continue;
        uint32_t vid_offset = read_be32(ec + 16);
        if (vid_offset < sizeof(ec) || vid_offset > info->erasesize - sizeof(vid))
            continue;
        if (read_at(fd, pos + vid_offset, vid, sizeof(vid)) &&
            valid_ubi_header(vid, 0x55424921u) && read_be32(vid + 8) == UBI_LAYOUT_ID)
            return (int)vid_offset;
    }
    return 0;
}

static int attach_ubi(void)
{
    int mtd = find_ubi_mtd();
    if (mtd < 0)
        return -1;
    char path[64], val[32], number[16];
    char size[32];
    append_int(size, 0, sizeof(size), UBI_BYTES);
    if (!read_attr("/sys/class/mtd/mtd", mtd, "/size", val, sizeof(val)) ||
        !c_streq(val, size))
        return -1;
    append_int(number, 0, sizeof(number), mtd);
    for (int i = 0; i < 32; i++) {
        if (read_attr("/sys/class/ubi/ubi", i, "/mtd_num", val, sizeof(val)) &&
            c_streq(val, number))
            return i;
    }

    indexed_path(path, sizeof(path), "/dev/mtd", mtd);
    append_str(path, c_strlen(path), sizeof(path), "ro");
    long fd = sys_open(path, O_RDONLY | O_CLOEXEC, 0);
    if (fd < 0)
        return -1;
    struct mtd_info info;
    int vid_offset = 0;
    if (syscall3(SYS_IOCTL, fd, MEMGETINFO, (long)&info) == 0)
        vid_offset = ubi_layout_vid_offset((int)fd, &info);
    sys_close((int)fd);
    if (!vid_offset)
        return -1;
    fd = sys_open("/dev/ubi_ctrl", O_RDONLY | O_CLOEXEC, 0);
    if (fd < 0)
        return -1;
    struct ubi_attach_req req = {
        .ubi_num = -1, .mtd_num = mtd, .vid_hdr_offset = vid_offset
    };
    long rc = syscall3(SYS_IOCTL, fd, UBI_IOCATT, (long)&req);
    sys_close((int)fd);
    return rc < 0 ? -1 : req.ubi_num;
}

static long mount_stage_fs(const char *source, const char *target, const char *type,
                           unsigned int flags, const char *options)
{
    return syscall5(SYS_MOUNT, (long)source, (long)target, (long)type,
                    flags | MS_NODEV | MS_NOSUID, (long)options);
}

static int mount_ubi_ubifs(int ubi, const char *volume, const char *target, unsigned int flags)
{
    char source[48];
    size_t pos = indexed_path(source, sizeof(source), "ubi", ubi);
    pos = append_str(source, pos, sizeof(source), ":");
    append_str(source, pos, sizeof(source), volume);
    return mount_stage_fs(source, target, "ubifs", flags, NULL) == 0;
}

static int mount_ubi_erofs(int ubi)
{
    char prefix[64], path[80], name[32];
    size_t pos = indexed_path(prefix, sizeof(prefix), "/sys/class/ubi/ubi", ubi);
    append_str(prefix, pos, sizeof(prefix), "_");
    /* UBI user volumes are numbered 0..127. Only expose the named rootfs. */
    for (int vol = 0; vol < 128; vol++) {
        if (!read_attr(prefix, vol, "/name", name, sizeof(name)) ||
            !c_streq(name, "rootfs"))
            continue;
        pos = indexed_path(path, sizeof(path), "/dev/ubi", ubi);
        pos = append_str(path, pos, sizeof(path), "_");
        append_int(path, pos, sizeof(path), vol);
        long fd = sys_open(path, O_RDONLY | O_CLOEXEC, 0);
        if (fd < 0)
            return 0;
        uint8_t request[128] = {0};
        (void)syscall3(SYS_IOCTL, fd, UBI_IOCVOLCRBLK, (long)request);
        sys_close((int)fd);
        pos = indexed_path(path, sizeof(path), "/dev/ubiblock", ubi);
        pos = append_str(path, pos, sizeof(path), "_");
        append_int(path, pos, sizeof(path), vol);
        return mount_stage_fs(path, "/mnt/rootfs", "erofs", MS_RDONLY, NULL) == 0;
    }
    return 0;
}

static int ensure_overlay_dir(const char *path)
{
    (void)sys_mkdir(path, 0700);
    long fd = sys_open(path, O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (fd < 0)
        return 0;
    sys_close((int)fd);
    return 1;
}

static const char *mount_nand_runtime(void)
{
    if (path_presence("/dev/mtd0") != 1)
        return "";
    int ubi = attach_ubi();
    if (ubi < 0)
        return "";
    say_console("Stage-N1: UBI attached\n");
    if (mount_ubi_ubifs(ubi, "rootfs", "/mnt/rootfs", MS_RDONLY)) {
        /* A regular rootfs.erofs inside UBIFS also works on kernels without ubiblock. */
        const char *image = "/mnt/rootfs/rootfs.erofs";
        if (path_presence(image) == 1 &&
            mount_stage_fs(image, "/mnt/rootfs", "erofs", MS_RDONLY, NULL) == 0)
            say_console("Stage-N1: file-backed EROFS mounted\n");
    } else if (!mount_ubi_erofs(ubi)) {
        say_console("Stage-N1: usable rootfs volume unavailable\n");
        return "";
    }

    if (mount_ubi_ubifs(ubi, "persist", "/mnt/persist", 0) &&
        ensure_overlay_dir("/mnt/persist/upper") && ensure_overlay_dir("/mnt/persist/work") &&
        mount_stage_fs("overlay", "/mnt/runtime", "overlay", 0,
                       "lowerdir=/mnt/rootfs,upperdir=/mnt/persist/upper,workdir=/mnt/persist/work") == 0)
        return "/mnt/runtime";
    return "/mnt/rootfs";
}
#endif

static void spawn_stage1_script(void)
{
#ifndef HOST_TEST
    long pid = syscall0(SYS_FORK);
    if (pid == 0) {
        long dn = sys_open("/dev/null", O_RDONLY, 0);
        if (dn >= 0) {
            syscall2(SYS_DUP2, dn, 0);
            if (dn > 2)
                sys_close((int)dn);
        }
        long lf = sys_open("/var/log/l3b-start.log", O_WRONLY | O_CREAT | O_APPEND, 0644);
        if (lf >= 0) {
            syscall2(SYS_DUP2, lf, 1);
            syscall2(SYS_DUP2, lf, 2);
            if (lf > 2)
                sys_close((int)lf);
        }
        const char *runtime = CATPLAY_RAM_FLASHER ? "" : mount_nand_runtime();
        char *const argv[] = {"/bin/busybox", "sh", "/etc/l3b-start.sh", (char *)runtime, NULL};
        char *const envp[] = {"PATH=/bin:/usr/bin:/sbin:/usr/sbin", "HOME=/root", "TERM=linux", NULL};
        syscall3(SYS_EXECVE, (long)"/bin/busybox", (long)argv, (long)envp);
        syscall1(SYS_EXIT, 127);
    }
#endif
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
    p = append_str(reply, p, sizeof(reply), " ncm=");
    p = append_int(reply, p, sizeof(reply), g_ncm_active);
    p = append_str(reply, p, sizeof(reply), " zero_nand=");
    p = append_str(reply, p, sizeof(reply), zero_nand());
    p = append_str(reply, p, sizeof(reply), " uptime=\"");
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
        "/sys/class/net",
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
            for (int lines = 0; lines < 24 && total < 8192; lines++) {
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

static void handle_sh_command(int out_fd, char *cmd)
{
    while (*cmd == ' ' || *cmd == '\t')
        cmd++;
    if (cmd[0] == '\0') {
        write_text(out_fd, "ERR empty_sh_cmd\n");
        return;
    }

    int pfd[2];
#ifdef HOST_TEST
    if (pipe(pfd) < 0) {
        write_text(out_fd, "ERR pipe_failed\n");
        return;
    }
    (void)fcntl(pfd[0], F_SETFL, O_NONBLOCK);
    pid_t pid = fork();
    if (pid < 0) {
        close(pfd[0]);
        close(pfd[1]);
        write_text(out_fd, "ERR fork_failed\n");
        return;
    }
    if (pid == 0) {
        close(pfd[0]);
        int dn = open("/dev/null", O_RDONLY);
        if (dn >= 0) {
            dup2(dn, 0);
            if (dn > 2)
                close(dn);
        }
        dup2(pfd[1], 1);
        dup2(pfd[1], 2);
        if (pfd[1] > 2)
            close(pfd[1]);
        const char *sh = getenv("CATPLAY_TEST_SH");
        if (!sh || !*sh)
            sh = "/bin/sh";
        char *const argv[] = {(char *)sh, "-c", cmd, NULL};
        execv(sh, argv);
        _exit(127);
    }
#else
    if (syscall2(SYS_PIPE2, (long)pfd, O_CLOEXEC) < 0) {
        write_text(out_fd, "ERR pipe_failed\n");
        return;
    }
    (void)syscall3(SYS_FCNTL, pfd[0], F_SETFL, O_NONBLOCK);
    long pid = syscall0(SYS_FORK);
    if (pid < 0) {
        sys_close(pfd[0]);
        sys_close(pfd[1]);
        write_text(out_fd, "ERR fork_failed\n");
        return;
    }
    if (pid == 0) {
        sys_close(pfd[0]);
        long dn = sys_open("/dev/null", O_RDONLY, 0);
        if (dn >= 0) {
            syscall2(SYS_DUP2, dn, 0);
            if (dn > 2)
                sys_close((int)dn);
        }
        syscall2(SYS_DUP2, pfd[1], 1);
        syscall2(SYS_DUP2, pfd[1], 2);
        if (pfd[1] > 2)
            sys_close(pfd[1]);
        char *const argv[] = {"/bin/busybox", "sh", "-c", cmd, NULL};
        char *const envp[] = {"PATH=/bin:/usr/bin:/sbin:/usr/sbin", "HOME=/root", "TERM=linux", NULL};
        syscall3(SYS_EXECVE, (long)"/bin/busybox", (long)argv, (long)envp);
        syscall1(SYS_EXIT, 127);
    }
#endif

    sys_close(pfd[1]);
    write_text(out_fd, "SH_BEGIN\n");

    char buf[512];
    size_t total = 0;
    const size_t cap = 262144u;
    unsigned int elapsed_ms = 0;
    unsigned int burst = 0;
    unsigned int wd_tick = 0;
    int last_nl = 1;
    int truncated = 0;

    while (elapsed_ms < SH_TIMEOUT_MS) {
        if (++wd_tick >= 20u) {
            wd_tick = 0;
            flasher_watchdog_feed();
        }
        long n = sys_read(pfd[0], buf, sizeof(buf));
        if (n > 0) {
            if (++burst >= 64u) {
                burst = 0;
                elapsed_ms += 1u;
            }
            if (total < cap) {
                size_t to_write = (size_t)n;
                if (total + to_write > cap) {
                    to_write = cap - total;
                    truncated = 1;
                }
                write_all(out_fd, buf, to_write);
                total += to_write;
                if (to_write > 0)
                    last_nl = (buf[to_write - 1] == '\n');
            } else {
                truncated = 1;
            }
            continue;
        }
        if (n == 0)
            break;
        if (n == -EINTR)
            continue;
        if (n != -EAGAIN)
            break;
        sys_sleep_ms(20);
        elapsed_ms += 20u;
    }

    int timed_out = (elapsed_ms >= SH_TIMEOUT_MS);
    if (timed_out) {
#ifdef HOST_TEST
        kill(pid, SIGKILL);
#else
        syscall2(SYS_KILL, pid, SIGKILL);
#endif
    }
    sys_close(pfd[0]);

    int status = 0;
    long wr = 0;
    for (unsigned int w = 0; w < 50u; w++) {
#ifdef HOST_TEST
        wr = waitpid(pid, &status, WNOHANG);
#else
        wr = syscall4(SYS_WAIT4, pid, (long)&status, WNOHANG, 0);
#endif
        if (wr == pid || wr < 0)
            break;
        sys_sleep_ms(10);
    }
    if (wr == 0) {
#ifdef HOST_TEST
        kill(pid, SIGKILL);
        waitpid(pid, &status, 0);
#else
        syscall2(SYS_KILL, pid, SIGKILL);
        syscall4(SYS_WAIT4, pid, (long)&status, 0, 0);
#endif
        timed_out = 1;
    }

    int rc;
    if ((status & 0x7f) == 0)
        rc = (status >> 8) & 0xff;
    else
        rc = 128 + (status & 0x7f);

    if (!last_nl)
        write_text(out_fd, "\n");
    if (truncated)
        write_text(out_fd, "[TRUNCATED 256KiB]\n");
    if (timed_out)
        write_text(out_fd, SH_TIMEOUT_LABEL);

    char end_line[64];
    size_t ep = append_str(end_line, 0, sizeof(end_line), "SH_END rc=");
    ep = append_int(end_line, ep, sizeof(end_line), rc);
    ep = append_str(end_line, ep, sizeof(end_line), "\n");
    write_all(out_fd, end_line, ep);
}

static void handle_command(int out_fd, char *cmd, const char *udc_name, int *want_reboot_fel)
{
    trim_trailing(cmd);
    if (cmd[0] == '\0')
        return;
    if (c_streq(cmd, "PING")) {
        if (g_ncm_active)
            write_text(out_fd, "PONG catplay-v851se-ram-diag ncm=1\n");
        else
            write_text(out_fd, "PONG catplay-v851se-ram-diag ncm=0\n");
    } else if (c_streq(cmd, "STATUS")) {
        emit_status(out_fd, udc_name);
    } else if (c_streq(cmd, "WDT")) {
        emit_watchdogs(out_fd);
    } else if (c_streq(cmd, "MEM")) {
        emit_mem(out_fd);
    } else if (c_streq(cmd, "BUS")) {
        emit_bus(out_fd);
    } else if (c_streq(cmd, "DMESG")) {
        emit_dmesg(out_fd);
    } else if (c_starts_with(cmd, "SH ") || c_streq(cmd, "SH")) {
        handle_sh_command(out_fd, cmd + 2);
    } else if (c_streq(cmd, "REBOOT_FEL")) {
        write_text(out_fd, "OK rebooting to fel\n");
        *want_reboot_fel = 1;
    } else {
        write_text(out_fd, "ERR unknown_cmd; commands: PING STATUS MEM BUS DMESG SH WDT REBOOT_FEL\n");
    }
}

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
        long fd = sys_open(path, O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC, 0);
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
    char line[1024];
    size_t line_len = 0;
    int discard_line = 0;
    int want_reboot_fel = 0;

    say_console("CATPLAY STAGE-N1 INIT: mounting virtual filesystems for COM4 diagnostics\n");
    if (mount_virtual_filesystems() < 0) {
        say_console("CATPLAY L3B INIT: mount or gadget setup failed; sleeping safely\n");
#ifdef HOST_TEST
        return;
#else
        for (;;)
            sys_sleep_ms(1000);
#endif
    }
    flasher_watchdog_feed();
    if (setup_usb_gadget(udc_name, sizeof(udc_name)) < 0) {
        say_console("CATPLAY L3B INIT: mount or gadget setup failed; sleeping safely\n");
#ifdef HOST_TEST
        return;
#else
        for (;;)
            sys_sleep_ms(1000);
#endif
    }

    spawn_stage1_script();

    say_console("CATPLAY L3B INIT: USB gadget bound to UDC ");
    say_console(udc_name);
    say_console("\n");

    int tty_fd = open_tty_gs0();
    if (tty_fd >= 0) {
        tx_failed = 0;
        write_text(tty_fd, "CATPLAY_L3B_DIAG ready zero_nand=");
        write_text(tty_fd, zero_nand());
        write_text(tty_fd, "\n");
        emit_status(tty_fd, udc_name);
    }

    unsigned int tick = 0;
    unsigned int hb_ticks = 0;
    unsigned int wd_ticks = 0;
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
        reap_children();
        if (++wd_ticks >= 10u) {
            wd_ticks = 0;
            flasher_watchdog_feed();
        }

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
                write_text(tty_fd, "\nCATPLAY_L3B_DIAG reattached\n");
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
                        if (discard_line) {
                            write_text(tty_fd, "ERR invalid_line\n");
                        } else {
                            line[line_len] = '\0';
                            handle_command(tty_fd, line, udc_name, &want_reboot_fel);
                        }
                        line_len = 0;
                        discard_line = 0;
                        if (want_reboot_fel || tx_failed)
                            break;
                    } else if ((ch < 32 && ch != '\t') || ch > 126 || line_len + 1 >= sizeof(line)) {
                        discard_line = 1;
                    } else if (!discard_line) {
                        line[line_len++] = ch;
                    }
                }
                if (want_reboot_fel) {
                    sys_close(tty_fd);
                    tty_fd = -1;
                    want_reboot_fel = 0;
#ifdef HOST_TEST
                    break;
#else
                    sys_sleep_ms(150);
                    syscall0(SYS_SYNC);
                    syscall4(SYS_REBOOT, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
                             LINUX_REBOOT_CMD_RESTART2, (long)"usb");
                    syscall4(SYS_REBOOT, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
                             LINUX_REBOOT_CMD_RESTART, 0);
#endif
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
