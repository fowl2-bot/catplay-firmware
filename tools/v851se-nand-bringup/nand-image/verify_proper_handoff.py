"""Exercise the pinned U-Boot handoff code on a bounded host memory model."""
import ctypes as C

# The host maps only the byte buffers copied by bootm. The address allocator is
# the original U-Boot function with small substitutes for its list and hooks.
PRELUDE = r"""
#include <libfdt.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef unsigned long ulong, phys_addr_t, phys_size_t;
typedef unsigned int u32;
typedef unsigned long long u64;

#define CONFIG_MP 0
#define CONFIG_CMD_FDT 0
#define IS_ENABLED(x) (x)
#define CHUNKSZ 65536
#define ARCH_DMA_MINALIGN 64
#define BOOTSTAGE_ID_COPY_RAMDISK 0
#define CONFIG_NR_DRAM_BANKS 1
#define ALIGN_DOWN(n,a) ((n)&~((a)-1))
#define ALIGN(n,a) ALIGN_DOWN((n)+(a)-1,a)
#define min(a,b) ((a)<(b)?(a):(b))
#define max(a,b) ((a)>(b)?(a):(b))
#define LMB_ALLOC_ANYWHERE ((phys_addr_t)-1)
#define LMB_NONE 0
#define LMB_NOOVERWRITE 1
#define LMB_MAP_OP_RESERVE 0
#define debug(...) ((void)0)
#define log_debug(...) ((void)0)
#define printf(...) ((void)0)
#define puts(...) ((void)0)

enum lmb_mem_type { LMB_MEM_ALLOC_ADDR, LMB_MEM_ALLOC_MAX, LMB_MEM_ALLOC_ANY };
struct lmb_region { phys_addr_t base; phys_size_t size; };
struct alist { struct lmb_region *data; long count; };
static struct { struct alist used_mem, available_mem; } lmb;
static struct { struct { phys_addr_t start; phys_size_t size; } dram[1]; } global_data;
#define gd (&global_data)

static const unsigned char *rd_src;
static unsigned char *rd_copy, *dt_copy;
static ulong rd_src_addr, rd_dst_addr, dt_dst_addr;
static size_t rd_size, dt_capacity;
static int copied, fail_alloc;

static char *env_get(const char *name) {
    return !strcmp(name, "initrd_high") || !strcmp(name, "fdt_high") ? "41000000" : NULL;
}
static ulong hextoul(const char *s, char **end) { return strtoul(s, end, 16); }
static ulong env_get_bootm_low(void) { return 0x40000000; }
static ulong env_get_bootm_mapsize(void) { return 0x02000000; }
static void bootstage_mark(int id) { (void)id; }
static void flush_cache(ulong start, ulong len) { (void)start; (void)len; }
static void fdt_error(const char *msg) { (void)msg; }
static void set_working_fdt_addr(ulong addr) { (void)addr; }
static phys_addr_t map_to_sysmem(const void *p) { return (uintptr_t)p; }
static void *map_sysmem(phys_addr_t addr, phys_size_t len) {
    dt_dst_addr = addr;
    return len <= dt_capacity ? dt_copy : NULL;
}
static void memmove_wd(void *to, void *from, size_t len, ulong chunk) {
    (void)chunk;
    rd_dst_addr = (uintptr_t)to;
    if ((uintptr_t)from != rd_src_addr || len != rd_size)
        return;
    memmove(rd_copy, rd_src, len);
    copied = 1;
}
static long lmb_overlap_checks(struct alist *list, ulong base, ulong size,
                               u32 flags, int check) {
    (void)flags; (void)check;
    for (long i = 0; i < list->count; ++i) {
        struct lmb_region r = list->data[i];
        if (base < r.base + r.size && r.base < base + size)
            return i;
    }
    return -1;
}
static int lmb_add_region_flags(struct alist *list, ulong base, ulong size, u32 flags) {
    (void)flags;
    list->data[list->count++] = (struct lmb_region){base, size};
    return 0;
}
static int lmb_map_update_notify(ulong base, ulong size, int op, u32 flags) {
    (void)base; (void)size; (void)op; (void)flags;
    return 0;
}
"""

ALLOC_BRIDGE = r"""
static int lmb_alloc_mem(enum lmb_mem_type type, u64 align, phys_addr_t *addr,
                         phys_size_t len, u32 flags) {
    if (fail_alloc || type != LMB_MEM_ALLOC_MAX || align != 0x1000 ||
        *addr != 0x41000000 || !len)
        return -1;
    return _lmb_alloc_base(len, align, addr, flags);
}
"""

ENTRY = r"""
int test_handoff(const unsigned char *rd, ulong rd_addr, ulong rd_len,
                 unsigned char *rd_out, char *dt, ulong dt_len,
                 unsigned char *dt_out, ulong dt_cap,
                 const struct lmb_region *ranges, ulong num_ranges,
                 int fail, ulong *result) {
    struct lmb_region available = {0x40000000, 0x04000000};
    struct lmb_region used[64];
    if (num_ranges > 62)
        return -1;
    memcpy(used, ranges, num_ranges * sizeof(*used));
    lmb.used_mem = (struct alist){used, num_ranges};
    lmb.available_mem = (struct alist){&available, 1};
    gd->dram[0].start = available.base;
    gd->dram[0].size = available.size;

    rd_src = rd;
    rd_src_addr = rd_addr;
    rd_size = rd_len;
    rd_copy = rd_out;
    dt_copy = dt_out;
    dt_capacity = dt_cap;
    fail_alloc = fail;
    copied = 0;

    if (boot_ramdisk_high(rd_addr, rd_len, &result[0], &result[1]))
        return 1;
    if (!copied || rd_dst_addr != result[0])
        return 2;
    if (boot_relocate_fdt(&dt, &dt_len) || (void *)dt != dt_out)
        return 3;
    if (fdt_initrd(dt, result[0], result[1]))
        return 4;
    result[2] = dt_dst_addr;
    result[3] = dt_dst_addr + dt_len;
    return 0;
}
"""


def compile_fixture(l3b, sources, config, out, run):
    handoff = l3b.HANDOFF
    lmb = (handoff.SOURCE / "lib/lmb.c").read_text()
    if handoff.sha(lmb.encode()) != "1555b4f1de70a74961e0aa963b4cdd009d9caa1d94978761f04e418039125d81":
        raise ValueError("U-Boot LMB source drift")
    fdt = sources["boot/fdt_support.c"]
    funcs = [
        (lmb, r"^static int _lmb_alloc_base\("),
        (fdt, r"^int fdt_find_or_add_subnode\("),
        (fdt, r"^static inline int fdt_setprop_uxx\("),
        (fdt, r"^int fdt_initrd\("),
        (sources["boot/image-board.c"], r"^int boot_ramdisk_high\("),
        (sources["boot/image-fdt.c"], r"^int boot_relocate_fdt\("),
    ]
    allocator, *bootm = (handoff.extract(source, pattern) for source, pattern in funcs)
    pad = next(line.split("=")[1] for line in config.splitlines()
               if line.startswith("CONFIG_SYS_FDT_PAD="))
    source = out / "n1-handoff.c"
    library = out / "n1-handoff.so"
    source.write_text(f"#define CONFIG_SYS_FDT_PAD {pad}\n" + PRELUDE + allocator +
                      ALLOC_BRIDGE + "\n".join(bootm) + ENTRY)
    run(l3b.BOOT / "bin/cc", "-shared", "-fPIC", "-O2", "-Wall",
        "-o", library, source, "-L" + str(l3b.LIB),
        "-Wl,-rpath," + str(l3b.LIB), "-lfdt", cwd=out)
    return library, int(pad, 0)


def verify_handoff(l3b, fixture, pad, dtb, initrd, initrd_source, ranges):
    so = C.CDLL(str(fixture))
    execute = so.test_handoff
    execute.argtypes = [C.c_void_p, C.c_ulong, C.c_ulong, C.c_void_p,
                        C.c_void_p, C.c_ulong, C.c_void_p, C.c_ulong,
                        C.c_void_p, C.c_ulong, C.c_int, C.POINTER(C.c_ulong)]
    execute.restype = C.c_int
    rs = (C.c_ulong * (2 * len(ranges)))(
        *(v for _, start, end in ranges for v in (start, end - start)))
    relocated_rd = C.create_string_buffer(len(initrd))
    relocated_dt = C.create_string_buffer(len(dtb) + pad)
    measured = (C.c_ulong * 4)()
    args = (initrd, initrd_source, len(initrd), relocated_rd, dtb, len(dtb),
            relocated_dt, len(relocated_dt), rs, len(ranges))
    if execute(*args, 1, measured) != 1 or execute(*args, 0, measured) != 0:
        raise ValueError("native bootm host handoff failed")
    start, end, dt_start, dt_end = measured
    if relocated_rd.raw != initrd or end - start != len(initrd):
        raise ValueError("initrd bytes or bounds changed during relocation")
    fdt_api = l3b.HANDOFF.F
    tree = fdt_api.Fdt(relocated_dt.raw, str(l3b.LIBFDT))
    chosen = tree.path("/chosen")
    observed = tuple(fdt_api.u32(tree.prop(chosen, f"linux,initrd-{key}"), key)
                     for key in ("start", "end"))
    if observed != (start, end) or tree.prop(chosen, "bootargs") != b"rdinit=/init\0":
        raise ValueError("invalid /chosen handoff")
    lib = C.CDLL(str(l3b.LIBFDT))
    lib.fdt_num_mem_rsv.argtypes = [C.c_void_p]
    lib.fdt_get_mem_rsv.argtypes = [C.c_void_p, C.c_int,
                                  C.POINTER(C.c_uint64), C.POINTER(C.c_uint64)]
    reservations = set()
    for index in range(lib.fdt_num_mem_rsv(relocated_dt)):
        address, size = C.c_uint64(), C.c_uint64()
        if lib.fdt_get_mem_rsv(relocated_dt, index, C.byref(address), C.byref(size)):
            raise ValueError("invalid FDT reservation")
        reservations.add((address.value, size.value))
    if (start, end - start) not in reservations:
        raise ValueError("fdt_initrd did not reserve the initrd")
    return [("relocated-initrd", start, end), ("relocated-fdt-with-padding", dt_start, dt_end)]
