/* Read-only V851SE SPI-NAND acquisition over Linux /dev/mem. */
#include "v851se_spi0_ro.h"

#define MAX_PAGE_BYTES (16384u + 1024u)
#define ROW_LIMIT BIT(24)
#define PLANE_BIT 12u
#define PLANE_COLUMN BIT(PLANE_BIT)

static int read_page(const struct spi0 *bus, u32 page, u32 bytes, u32 plane,
                     u8 *data, u8 *status)
{
    const u8 row[] = {OP_PAGE, page >> 16, page >> 8, page};
    int rc = spi0_xfer(bus, row, sizeof(row), 0, 0);
    if (rc)
        return rc;
    for (u32 poll = 0; poll < 1000; ++poll) {
        rc = get_feature(bus, 0xc0u, status);
        if (rc)
            return rc;
        if (!(*status & 1u))
            break;
    }
    if (*status & 1u)
        return SPI_NAND_BUSY;

    for (u32 offset = 0; offset < bytes; ) {
        u32 len = bytes - offset;
        if (len > CACHE_CHUNK)
            len = CACHE_CHUNK;
        const u32 column = offset | plane;
        const u8 tx[] = {OP_CACHE, column >> 8, column, 0};
        rc = spi0_xfer(bus, tx, sizeof(tx), data + offset, len);
        if (rc)
            return rc;
        offset += len;
    }
    return SPI_OK;
}

#ifndef HOST_TEST

#define MAP_SIZE 4096u
#define SIGINT 2
#define SIGPIPE 13
#define SIGTERM 15
#define SIGXFSZ 25
#define SIG_BLOCK 0
#define SIG_UNBLOCK 1
#define HANDLED_SIGNALS (BIT(SIGINT - 1) | BIT(SIGTERM - 1) | BIT(SIGPIPE - 1) | BIT(SIGXFSZ - 1))
#define SA_SIGINFO 4u
#define SA_RESTORER 0x04000000u
#define EINTR 4
#define O_RDWR 2
#define O_SYNC 0x101000
#define O_WRONLY 1
#define O_CREAT 0x40
#define O_EXCL 0x80

enum {
    SYS_OPEN = 5, SYS_CLOSE = 6, SYS_WRITE = 4, SYS_MUNMAP = 91,
    SYS_NANOSLEEP = 162, SYS_RT_SIGACTION = 174, SYS_RT_SIGPROCMASK = 175,
    SYS_MMAP2 = 192,
    SYS_EXIT_GROUP = 248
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

static inline long syscall3(long n, long a, long b, long c)
{
    return syscall6(n, a, b, c, 0, 0, 0);
}

static volatile int stop_signal;
static const struct spi0 *volatile active_bus;
static u8 page_buffer[MAX_PAGE_BYTES];
static int interrupted(void) { return stop_signal != 0; }

static void on_signal(int sig)
{
    stop_signal = sig;
    const struct spi0 *bus = active_bus;
    if (bus) {
        /* Also restore if a signal arrives just before a blocking write. */
        (void)wait_clear(bus->spi + TCR, XCH);
        spi0_restore(bus);
        syscall3(SYS_EXIT_GROUP, 128 + sig, 0, 0);
    }
}

__attribute__((naked)) static void sigreturn(void)
{
    __asm__ volatile("mov r7, #173\n svc #0\n udf #0");
}

static int install_handlers(void)
{
    /* Linux ARM rt_sigaction uses the kernel layout and a 64-bit mask. */
    const struct {
        void (*handler)(int);
        unsigned long flags;
        void (*restorer)(void);
        u32 mask[2];
    } act = {on_signal, SA_SIGINFO | SA_RESTORER, sigreturn, {HANDLED_SIGNALS, 0}};

    return syscall6(SYS_RT_SIGACTION, SIGINT, (long)&act, 0, sizeof(act.mask), 0, 0) ||
           syscall6(SYS_RT_SIGACTION, SIGTERM, (long)&act, 0, sizeof(act.mask), 0, 0) ||
           syscall6(SYS_RT_SIGACTION, SIGPIPE, (long)&act, 0, sizeof(act.mask), 0, 0) ||
           syscall6(SYS_RT_SIGACTION, SIGXFSZ, (long)&act, 0, sizeof(act.mask), 0, 0);
}

static int mask_signals(int how)
{
    const u32 mask[] = {HANDLED_SIGNALS, 0};
    return syscall6(SYS_RT_SIGPROCMASK, how, (long)&mask, 0, sizeof(mask), 0, 0) != 0;
}

static void cs_high_delay(void)
{
    struct { long sec, nsec; } remaining = {0, 1000};
    long rc;
    do {
        rc = syscall3(SYS_NANOSLEEP, (long)&remaining, (long)&remaining, 0);
    } while (rc == -EINTR);
    if (rc)
        arm_cs_delay();
}

static address_t map_registers(int fd, u32 phys)
{
    address_t result = syscall6(SYS_MMAP2, 0, MAP_SIZE, 3, 1, fd, phys >> 12);
    return result >= (address_t)-4095 ? 0 : result;
}

static void unmap_registers(address_t address)
{
    if (address)
        syscall3(SYS_MUNMAP, address, MAP_SIZE, 0);
}

static int write_all(int fd, const void *buffer, u32 size)
{
    const u8 *data = buffer;
    while (size) {
        if (interrupted())
            return -1;
        long count = syscall3(SYS_WRITE, fd, (long)data, size);
        if (count == -EINTR)
            continue;
        if (count <= 0)
            return -1;
        data += count;
        size -= count;
    }
    return 0;
}

static u32 str_len(const char *s)
{
    u32 len = 0;
    while (s[len])
        ++len;
    return len;
}

static void message(const char *s)
{
    (void)syscall3(SYS_WRITE, 2, (long)s, str_len(s));
}

static int same(const char *left, const char *right)
{
    while (*left && *left == *right) {
        ++left;
        ++right;
    }
    return *left == *right;
}

static int parse_u32(const char *s, u32 *out)
{
    u32 val = 0;
    if (!*s)
        return -1;
    for (; *s; ++s) {
        u32 digit = (unsigned char)*s - '0';
        if (digit > 9 || val > 429496729u || (val == 429496729u && digit > 5))
            return -1;
        val = val * 10 + digit;
    }
    *out = val;
    return 0;
}

struct dump_args {
    u32 start, count, page_size, spare_size, pages_per_block, plane_bit;
    const char *meta;
};

static int parse_dump(int argc, char **argv, struct dump_args *args)
{
    const char *const options[] = {
        "--start-page", "--page-count", "--page-size", "--spare-size",
        "--pages-per-block", "--plane-bit", "--meta-file"
    };
    u32 *const values[] = {
        &args->start, &args->count, &args->page_size, &args->spare_size,
        &args->pages_per_block, &args->plane_bit
    };
    u32 seen = 0;
    for (int i = 2; i < argc; i += 2) {
        if (i + 1 >= argc)
            return -1;
        u32 opt = 0;
        while (opt < 7 && !same(argv[i], options[opt]))
            ++opt;
        if (opt == 7 || (seen & BIT(opt)))
            return -1;
        seen |= BIT(opt);
        if (opt == 6)
            args->meta = argv[i + 1];
        else if (parse_u32(argv[i + 1], values[opt]))
            return -1;
    }
    if ((seen & 15u) != 15u || !args->count || args->start >= ROW_LIMIT ||
        args->count > ROW_LIMIT - args->start || !args->page_size ||
        args->page_size > 16384 || args->spare_size > 1024 ||
        !args->pages_per_block || args->pages_per_block > 1024)
        return -1;
    if ((seen & BIT(5)) &&
        (args->plane_bit != PLANE_BIT || args->page_size + args->spare_size > PLANE_COLUMN))
        return -1;
    return 0;
}

static char *append(char *out, const char *s)
{
    while (*s)
        *out++ = *s++;
    return out;
}

static char *append_number(char *out, u32 val)
{
    char digits[10];
    u32 n = 0;
    do {
        digits[n++] = '0' + val % 10u;
        val /= 10u;
    } while (val);
    while (n)
        *out++ = digits[--n];
    return out;
}

static char *append_field(char *out, const char *name, u32 val)
{
    out = append(out, "\"");
    out = append(out, name);
    out = append(out, "\":");
    return append_number(out, val);
}

static char *append_hex(char *out, const u8 *data, u32 size)
{
    static const char hex[] = "0123456789abcdef";
    *out++ = '"';
    for (u32 i = 0; i < size; ++i) {
        *out++ = hex[data[i] >> 4];
        *out++ = hex[data[i] & 15u];
    }
    *out++ = '"';
    return out;
}

static int print_probe(const struct spi0 *bus, const struct probe_result *result)
{
    char json[320];
    char *out = append(json, "{");
    out = append_field(out, "pc_cfg0_init", bus->pc_cfg0_init);
    out = append_field(append(out, ","), "spi0_clk_init", bus->spi0_clk_init);
    out = append_field(append(out, ","), "spi_bgr_init", bus->spi_bgr_init);
    out = append_hex(append(out, ",\"rdid_no_dummy\":"), result->rdid_no_dummy, 4);
    out = append_hex(append(out, ",\"rdid_dummy0\":"), result->rdid_dummy0, 4);
    const char *const fields[] = {"feat_a0", "feat_b0", "feat_c0", "feat_d0"};
    for (u32 i = 0; i < 4; ++i)
        out = append_field(append(out, ","), fields[i], result->features[i]);
    out = append(out, ",\"opcodes_used\":[\"0x9f\",\"0x0f\"]}\n");
    return write_all(1, json, out - json);
}

static const char *spi_error_message(int rc)
{
    switch (rc) {
    case SPI_OK: return "complete";
    case SPI_RESET_TIMEOUT: return "SPI0 reset timed out";
    case SPI_FIFO_TIMEOUT: return "SPI0 FIFO reset timed out";
    case SPI_EXCHANGE_TIMEOUT: return "SPI0 exchange timed out";
    case SPI_OVERFLOW: return "SPI0 RX FIFO overflow";
    case SPI_BAD_COUNT: return "wrong SPI0 transfer length";
    case SPI_REJECTED: return "SPI0 opcode rejected";
    case SPI_INTERRUPTED: return "interrupted";
    case SPI_NAND_BUSY: return "SPI-NAND page read timed out";
    default: return "mapping or output failed";
    }
}

static void dump_summary(const struct dump_args *args, u32 count, int rc)
{
    char json[240];
    char *out = append_field(append(json, "{"), "start_page", args->start);
    out = append_field(append(out, ","), "pages_requested", args->count);
    out = append_field(append(out, ","), "pages_written", count);
    out = append_field(append(out, ","), "raw_page_size", args->page_size + args->spare_size);
    out = append_field(append(out, ","), "status", rc);
    out = append_field(append(out, ","), "signal", stop_signal);
    out = append(out, ",\"message\":\"");
    out = append(out, spi_error_message(rc));
    out = append(out, "\"}\n");
    (void)syscall3(SYS_WRITE, 2, (long)json, out - json);
}

static const char usage[] =
    "Usage: v851se_spinand_ro_dump --probe\n"
    "       v851se_spinand_ro_dump --dump-range --start-page N --page-count M\n"
    "         --page-size P --spare-size S [--pages-per-block N] [--plane-bit 12]\n"
    "         [--meta-file NEW_PATH]\n";

__attribute__((used, noinline)) static int run(int argc, char **argv)
{
    if (argc == 2 && same(argv[1], "--help"))
        return write_all(1, usage, sizeof(usage) - 1) != 0;
    int probe = argc == 2 && same(argv[1], "--probe");
    struct dump_args args = {.pages_per_block = 64};
    if (!probe && (argc < 2 || !same(argv[1], "--dump-range") || parse_dump(argc, argv, &args))) {
        message(usage);
        return 2;
    }
    if (install_handlers()) {
        message("could not install ARM signal handlers\n");
        return 1;
    }
    int fd = syscall3(SYS_OPEN, (long)"/dev/mem", O_RDWR | O_SYNC, 0);
    if (fd < 0) {
        message("could not open /dev/mem\n");
        return 1;
    }
    struct spi0 bus;
    bus.spi = map_registers(fd, SPI0_BASE);
    bus.ccu = map_registers(fd, CCU_BASE);
    bus.pio = map_registers(fd, PIO_BASE);
    syscall3(SYS_CLOSE, fd, 0, 0);

    int rc = SPI_OUTPUT_ERROR, meta = -1;
    u32 count = 0;
    struct probe_result result;
    if (!bus.spi || !bus.ccu || !bus.pio) {
        message("could not map SPI0, CCU and PIO\n");
        goto cleanup;
    }
    if (args.meta) {
        meta = syscall3(SYS_OPEN, (long)args.meta, O_WRONLY | O_CREAT | O_EXCL, 0600);
        if (meta < 3) {
            message("could not create status file\n");
            goto cleanup;
        }
    }
    /* The handler may take ownership only while the saved state is valid
       and the controller is clocked. Block it across those transitions. */
    if (mask_signals(SIG_BLOCK)) {
        message("could not block signals for SPI0 setup\n");
        goto cleanup;
    }
    if (interrupted()) {
        rc = SPI_INTERRUPTED;
        (void)mask_signals(SIG_UNBLOCK);
        goto cleanup;
    }
    rc = spi0_init(&bus);
    if (rc) {
        spi0_restore(&bus);
        (void)mask_signals(SIG_UNBLOCK);
        goto cleanup;
    }
    active_bus = &bus;
    if (mask_signals(SIG_UNBLOCK))
        rc = SPI_OUTPUT_ERROR;
    if (!rc && probe)
        rc = read_probe(&bus, &result);
    u32 bytes = args.page_size + args.spare_size;
    for (; !rc && count < args.count; ++count) {
        u32 page = args.start + count;
        u32 plane = args.plane_bit ? (page / args.pages_per_block & 1u) << PLANE_BIT : 0;
        u8 status;
        rc = read_page(&bus, page, bytes, plane, page_buffer, &status);
        if (rc)
            break;
        if (write_all(1, page_buffer, bytes) || (meta >= 0 && write_all(meta, &status, 1))) {
            rc = SPI_OUTPUT_ERROR;
            break;
        }
    }
    if (mask_signals(SIG_BLOCK) && !rc)
        rc = SPI_OUTPUT_ERROR;
    active_bus = 0;
    spi0_restore(&bus);
    if (mask_signals(SIG_UNBLOCK) && !rc)
        rc = SPI_OUTPUT_ERROR;
    if (!rc && probe && print_probe(&bus, &result))
        rc = SPI_OUTPUT_ERROR;

cleanup:
    if (meta >= 0 && syscall3(SYS_CLOSE, meta, 0, 0) && !rc)
        rc = SPI_OUTPUT_ERROR;
    unmap_registers(bus.spi);
    unmap_registers(bus.ccu);
    unmap_registers(bus.pio);
    if (!probe)
        dump_summary(&args, count, rc);
    else if (rc) {
        message("SPI-NAND probe failed: ");
        message(spi_error_message(rc));
        message("\n");
    }
    return stop_signal ? 128 + stop_signal : rc;
}

__attribute__((naked, noreturn)) void _start(void)
{
    __asm__ volatile("ldr r0, [sp]\n add r1, sp, #4\n bl run\n"
                     "mov r7, #248\n svc #0\n udf #0");
}

#endif
