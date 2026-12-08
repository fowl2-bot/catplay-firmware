// SPDX-License-Identifier: MIT
/* One-shot NV12 diagnostic, invoked only by the RAM-only PID 1. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/magic.h>
#include <linux/videodev2.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/sysmacros.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern int cedrus_stress_main(int, char **);
static const char device[] = "/dev/video1";
static const char selector[] = "file cedrus_enc_h264_v2.c format \"e230 \" ";
#define CAP_BYTES (1024 * 1024)
#define TRACE_BYTES (64 * 1024)

static int trace_set(int fd, int on)
{
    char cmd[128];
    int n = snprintf(cmd, sizeof(cmd), "%s%s\n", selector, on ? "+p" : "-p");
    return n > 0 && n < (int)sizeof(cmd) && write(fd, cmd, (size_t)n) == n ? 0 : -1;
}

static int exact_file(const char *path, const char *expected, size_t size)
{
    char buf[128];
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    ssize_t n = read(fd, buf, sizeof(buf));
    close(fd);
    return n == (ssize_t)size && !memcmp(buf, expected, size);
}

static int verified_boot(void)
{
    struct stat init, pid1;
    static const char disabled[] = "disabled";
    static const char *const nodes[] = {
        "/proc/device-tree/soc/spi@4025000/status",
        "/proc/device-tree/soc/mmc@4020000/status",
        "/proc/device-tree/soc/mmc@4021000/status",
        "/proc/device-tree/soc/mmc@4022000/status",
        "/proc/device-tree/soc/watchdog@20500a0/status",
    };
    /* This runner must be a direct child of the actual RAM diagnostic init. */
    if (getppid() != 1 || stat("/init", &init) ||
        stat("/proc/1/exe", &pid1) || init.st_dev != pid1.st_dev ||
        init.st_ino != pid1.st_ino ||
        !exact_file("/proc/device-tree/chosen/bootargs", "rdinit=/init", sizeof("rdinit=/init")))
        return 0;
    for (unsigned i = 0; i < sizeof(nodes)/sizeof(nodes[0]); ++i)
        if (!exact_file(nodes[i], disabled, sizeof(disabled))) return 0;
    return 1;
}

static int verified_device(void)
{
    int fd = open(device, O_RDWR | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    struct v4l2_capability c = {0};
    struct stat st;
    char devnum[64];
    int ok = fd >= 0 && !fstat(fd, &st) && S_ISCHR(st.st_mode) &&
             !ioctl(fd, VIDIOC_QUERYCAP, &c) &&
             !strncmp((char *)c.driver, "cedrus", sizeof(c.driver)) &&
             !strncmp((char *)c.card, "cedrus-enc", sizeof(c.card));
    if (ok) {
        int n = snprintf(devnum, sizeof(devnum), "%u:%u\n",
                         major(st.st_rdev), minor(st.st_rdev));
        ok = major(st.st_rdev) == 81 && n > 0 && n < (int)sizeof(devnum) &&
             exact_file("/sys/class/video4linux/video1/dev", devnum, (size_t)n);
    }
    if (fd >= 0) close(fd);
    return ok;
}

static int new_file(const char *path)
{
    return open(path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
}

/* Read only the new records after the test starts, never unrelated old logs. */
static int save_trace(int kmsg, int out)
{
    char buf[4096];
    size_t total = 0;
    for (unsigned i = 0; i < 1024; ++i) {
        ssize_t n = read(kmsg, buf, sizeof(buf)-1);
        if (n < 0 && errno == EAGAIN) return total ? 0 : -1;
        if (n <= 0) return -1; /* includes ring overrun */
        buf[n] = 0;
        if (!strstr(buf, "e230 ")) continue;
        if ((size_t)n > TRACE_BYTES-total || write(out, buf, (size_t)n) != n) return -1;
        total += (size_t)n;
    }
    return -1;
}

int main(void)
{
    struct statfs fs;
    struct utsname un;
    /* Do not run this binary from an installed root or the stock kernel. */
    if (statfs("/", &fs) || ((unsigned long)fs.f_type != RAMFS_MAGIC && (unsigned long)fs.f_type != TMPFS_MAGIC) ||
        uname(&un) || strcmp(un.release, "7.2.13-c2a-cedrus-diag") ||
        !verified_boot() || !verified_device()) return 2;
    int cap = new_file("/capture.h264"), metrics = new_file("/metrics.txt");
    int trace = new_file("/trace.txt");
    int control = open("/proc/dynamic_debug/control", O_WRONLY | O_CLOEXEC);
    int kmsg = open("/dev/kmsg", O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    int rc = 1, stuck = 0;
    if (cap < 0 || metrics < 0 || trace < 0 || control < 0 || kmsg < 0 ||
        lseek(kmsg, 0, SEEK_END) < 0) goto done;
    if (trace_set(control, 1)) goto disable;
    pid_t pid = fork();
    if (pid == 0) {
        struct rlimit fsize = {CAP_BYTES, CAP_BYTES}, core = {0, 0};
        if (setrlimit(RLIMIT_FSIZE, &fsize) || setrlimit(RLIMIT_CORE, &core) ||
            dup2(cap, STDOUT_FILENO) < 0 || dup2(metrics, STDERR_FILENO) < 0) _exit(2);
        close(cap); close(metrics); close(trace); close(control); close(kmsg);
        char *args[] = {"cedrus-stress", (char *)device, "nv12", NULL};
        int ret = cedrus_stress_main(3, args);
        fflush(NULL);
        _exit(ret);
    }
    if (pid > 0) {
        int status;
        struct timespec tick = {0, 100000000};
        for (unsigned i = 0; i < 150; ++i) {
            pid_t r = waitpid(pid, &status, WNOHANG);
            if (r == pid) {
                rc = WIFEXITED(status) && WEXITSTATUS(status) == 0 ? 0 : 1;
                pid = -1;
                break;
            }
            if (r < 0 && errno != EINTR) break;
            nanosleep(&tick, NULL);
        }
        if (pid > 0) {
            kill(pid, SIGKILL);
            /* Never retry or hang PID 1 if the device is stuck in kernel I/O. */
            for (unsigned i = 0; i < 10; ++i) {
                if (waitpid(pid, &status, WNOHANG) == pid) { pid = -1; break; }
                nanosleep(&tick, NULL);
            }
            rc = 3;
            stuck = pid > 0;
        }
    }
disable:
    if (trace_set(control, 0)) rc = 4;
    if (save_trace(kmsg, trace)) rc = 4;
done:
    if (cap >= 0) close(cap);
    if (metrics >= 0) close(metrics);
    if (trace >= 0) close(trace);
    if (control >= 0) close(control);
    if (kmsg >= 0) close(kmsg);
    /* Do not report completion while our encoder child might still exist.
     * PID 1 will stop the isolated process group and enter recovery mode. */
    if (stuck)
        for (;;) pause();
    return rc;
}
