/* SPDX-License-Identifier: MIT */
/* Included only in the diagnostic variant of the freestanding USB init. */
static int cedrus_started;
static int cedrus_done;

/* Even if SIGKILL cannot stop a task blocked in kernel I/O, never resume
 * commands after losing supervision. Physical recovery is required. */
static void cedrus_fail_stop(int fd, long child)
{
    if (child > 0) {
        syscall3(37, -child, 9, 0); /* kill isolated process group */
        syscall3(37, child, 9, 0);  /* also cover pre-setsid child */
    }
    write_text(fd, "ENCODE_END recovery_required\n");
    for (;;) {
        int status;
        syscall5(114, -1, (long)&status, 1, 0, 0);
        sys_sleep_ms(100);
    }
}

static int cedrus_command(int fd, const char *cmd)
{
    if (c_streq(cmd, "ENCODE")) {
        if (cedrus_started) {
            write_text(fd, "ERR one_shot\n");
            return 1;
        }
        cedrus_started = 1;
        write_text(fd, "ENCODE_BEGIN\n");
        long child = syscall1(2, 0); /* ARM EABI fork */
        if (child == 0) {
            if (syscall1(66, 0) < 0) { /* setsid: private process group */
                syscall1(1, 126);
                for (;;) {}
            }
            char *argv[] = {"/cedrus-runner", 0};
            char *env[] = {0};
            syscall3(11, (long)argv[0], (long)argv, (long)env);
            syscall1(1, 127);
            for (;;) {}
        }
        int status = -1;
        if (child > 0) {
            /* Runner has its own 15-second test deadline. Poll boundedly. */
            for (unsigned i = 0; i < 200; ++i) {
                if (syscall5(114, child, (long)&status, 1, 0, 0) == child) {
                    cedrus_done = 1;
                    break;
                }
                sys_sleep_ms(100);
            }
        }
        if (child > 0 && !cedrus_done)
            cedrus_fail_stop(fd, child);
        /* Encoded wait status: low byte zero is normal exit, high byte
         * zero is success. Any signal or nonzero exit fails. */
        if (cedrus_done && (status & 0xff) == 0 &&
            ((status >> 8) & 0xff) == 0)
            write_text(fd, "ENCODE_END unverified\n");
        else
            write_text(fd, "ENCODE_END failed_no_retry\n");
        return 1;
    }
    if (cmd[0] != 'R' || cmd[1] != ' ' || !cmd[2] || cmd[3] != ' ')
        return 0;
    const char *path = cmd[2] == 'C' ? "/capture.h264" :
                       cmd[2] == 'M' ? "/metrics.txt" :
                       cmd[2] == 'T' ? "/trace.txt" : 0;
    unsigned long limit = cmd[2] == 'T' ? 65536UL : 1048576UL;
    unsigned long offset = 0;
    const char *p = cmd+4;
    if (!path || !cedrus_done || !*p) goto bad;
    while (*p) {
        if (*p < '0' || *p > '9') goto bad;
        unsigned long digit = (unsigned long)(*p++ - '0');
        if (offset > (limit - digit)/10) goto bad;
        offset = offset*10 + digit;
    }
    if (offset == limit) { write_text(fd, "EOF\n"); return 1; }
    long in = sys_open(path, O_RDONLY, 0);
    if (in < 0) goto bad;
    unsigned char buf[256];
    long n = syscall3(19, in, offset, 0) == (long)offset ?
             sys_read((int)in, buf, limit-offset < sizeof(buf) ? limit-offset : sizeof(buf)) : -1;
    sys_close((int)in);
    if (n < 0) goto bad;
    if (!n) {
        write_text(fd, "EOF\n");
        return 1;
    }
    const char hex[] = "0123456789abcdef";
    char line[5 + 512 + 1];
    size_t k = append_str(line, 0, sizeof(line), "DATA ");
    for (long i = 0; i < n; ++i) {
        line[k++] = hex[buf[i] >> 4];
        line[k++] = hex[buf[i] & 15];
    }
    line[k++] = '\n';
    write_all(fd, line, k);
    return 1;
bad:
    write_text(fd, "ERR read\n");
    return 1;
}
