/*
 * Minimal diagnostic PID 1 for a RAM-only V851SE bring-up.
 *
 * ARM Linux EABI syscalls only: no libc, persistent storage, network, NAND,
 * USB, RTC, firmware updates or watchdog actuator. Built static ARM32.
 * NOT a deployed image or proven recovery route.
 */
typedef unsigned long size_t;
enum { NR_WRITE = 4, NR_NANOSLEEP = 162, NR_MOUNT = 21 };
#define SYSCALL3(n, a, b, c)                                 \
    ({ register long r0 __asm__("r0") = (long)(a);             \
       register long r1 __asm__("r1") = (long)(b);             \
       register long r2 __asm__("r2") = (long)(c);             \
       register long r7 __asm__("r7") = (long)(n);             \
       __asm__ volatile ("svc 0" : "+r"(r0)                  \
                         : "r"(r1), "r"(r2), "r"(r7)           \
                         : "memory", "cc");                   \
       r0; })
static long mount_virtual(const char *src, const char *dst, const char *type)
{
    register long r0 __asm__("r0") = (long)src;
    register long r1 __asm__("r1") = (long)dst;
    register long r2 __asm__("r2") = (long)type;
    register long r3 __asm__("r3") = 0;
    register long r4 __asm__("r4") = 0;
    register long r7 __asm__("r7") = NR_MOUNT;
    __asm__ volatile ("svc 0" : "+r"(r0)
                      : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r7)
                      : "memory", "cc");
    return r0;
}
static void say(const char *msg, size_t length)
{
    (void)SYSCALL3(NR_WRITE, 1, msg, length);
}
struct time_spec { long sec, nsec; };
__attribute__((noreturn, used))
void _start(void)
{
    static const char ready[] = "CATPLAY RAM-ONLY DIAGNOSTIC INIT: Linux PID1 reached (no persistent writes)\n";
    static const char virtual_fs[] = "CATPLAY RAM-ONLY: attempted proc/sys/devtmpfs mounts; USB/recovery NOT verified\n";
    const struct time_spec one_second = { 1, 0 };
    say(ready, sizeof(ready) - 1);
    /* Only volatile kernel pseudo-filesystems. Ignore mount failures for
       offline diagnostic; there is no verified physical user console yet. */
    (void)mount_virtual("proc", "/proc", "proc");
    (void)mount_virtual("sysfs", "/sys", "sysfs");
    (void)mount_virtual("devtmpfs", "/dev", "devtmpfs");
    say(virtual_fs, sizeof(virtual_fs) - 1);
    for (;;) (void)SYSCALL3(NR_NANOSLEEP, &one_second, 0, 0);
}
