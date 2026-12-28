#define CONFIG_SYS_FDT_PAD 0x3000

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
static int _lmb_alloc_base(phys_size_t size, ulong align,
			   phys_addr_t *addr, u32 flags)
{
	int ret;
	long i, rgn;
	phys_addr_t max_addr;
	phys_addr_t base = 0;
	phys_addr_t res_base;
	struct lmb_region *lmb_used = lmb.used_mem.data;
	struct lmb_region *lmb_memory = lmb.available_mem.data;

	max_addr = *addr;
	for (i = lmb.available_mem.count - 1; i >= 0; i--) {
		phys_addr_t lmbbase = lmb_memory[i].base;
		phys_size_t lmbsize = lmb_memory[i].size;

		if (lmbsize < size)
			continue;

		if (max_addr == LMB_ALLOC_ANYWHERE) {
			base = ALIGN_DOWN(lmbbase + lmbsize - size, align);
		} else if (lmbbase < max_addr) {
			base = lmbbase + lmbsize;
			if (base < lmbbase)
				base = -1;
			base = min(base, max_addr);
			base = ALIGN_DOWN(base - size, align);
		} else {
			continue;
		}

		while (base && lmbbase <= base) {
			rgn = lmb_overlap_checks(&lmb.used_mem, base, size,
						 LMB_NOOVERWRITE, true);
			if (rgn < 0) {
				/* This area isn't reserved, take it */
				if (lmb_add_region_flags(&lmb.used_mem, base,
							 size, flags))
					return 0;

				ret = lmb_map_update_notify(base, size,
							    LMB_MAP_OP_RESERVE,
							    flags);
				if (ret)
					return ret;
				*addr = base;
				return 0;
			}

			res_base = lmb_used[rgn].base;
			if (res_base < size)
				break;
			base = ALIGN_DOWN(res_base - size, align);
		}
	}

	log_debug("%s: Failed to allocate 0x%lx bytes below 0x%lx\n",
		  __func__, (ulong)size, (ulong)max_addr);

	return -1;
}
static int lmb_alloc_mem(enum lmb_mem_type type, u64 align, phys_addr_t *addr,
                         phys_size_t len, u32 flags) {
    if (fail_alloc || type != LMB_MEM_ALLOC_MAX || align != 0x1000 ||
        *addr != 0x41000000 || !len)
        return -1;
    return _lmb_alloc_base(len, align, addr, flags);
}
int fdt_find_or_add_subnode(void *fdt, int parentoffset, const char *name)
{
	int offset;

	offset = fdt_subnode_offset(fdt, parentoffset, name);

	if (offset == -FDT_ERR_NOTFOUND)
		offset = fdt_add_subnode(fdt, parentoffset, name);

	if (offset < 0)
		printf("%s: %s: %s\n", __func__, name, fdt_strerror(offset));

	return offset;
}
static inline int fdt_setprop_uxx(void *fdt, int nodeoffset, const char *name,
				  uint64_t val, int is_u64)
{
	if (is_u64)
		return fdt_setprop_u64(fdt, nodeoffset, name, val);
	else
		return fdt_setprop_u32(fdt, nodeoffset, name, (uint32_t)val);
}
int fdt_initrd(void *fdt, ulong initrd_start, ulong initrd_end)
{
	int   nodeoffset;
	int   err, j, total;
	int is_u64;
	uint64_t addr, size;

	/* just return if the size of initrd is zero */
	if (initrd_start == initrd_end)
		return 0;

	/* find or create "/chosen" node. */
	nodeoffset = fdt_find_or_add_subnode(fdt, 0, "chosen");
	if (nodeoffset < 0)
		return nodeoffset;

	total = fdt_num_mem_rsv(fdt);

	/*
	 * Look for an existing entry and update it.  If we don't find
	 * the entry, we will j be the next available slot.
	 */
	for (j = 0; j < total; j++) {
		err = fdt_get_mem_rsv(fdt, j, &addr, &size);
		if (addr == initrd_start) {
			fdt_del_mem_rsv(fdt, j);
			break;
		}
	}

	err = fdt_add_mem_rsv(fdt, initrd_start, initrd_end - initrd_start);
	if (err < 0) {
		printf("fdt_initrd: %s\n", fdt_strerror(err));
		return err;
	}

	is_u64 = (fdt_address_cells(fdt, 0) == 2);

	err = fdt_setprop_uxx(fdt, nodeoffset, "linux,initrd-start",
			      (uint64_t)initrd_start, is_u64);

	if (err < 0) {
		printf("WARNING: could not set linux,initrd-start %s.\n",
		       fdt_strerror(err));
		return err;
	}

	err = fdt_setprop_uxx(fdt, nodeoffset, "linux,initrd-end",
			      (uint64_t)initrd_end, is_u64);

	if (err < 0) {
		printf("WARNING: could not set linux,initrd-end %s.\n",
		       fdt_strerror(err));

		return err;
	}

	return 0;
}
int boot_ramdisk_high(ulong rd_data, ulong rd_len, ulong *initrd_start,
		      ulong *initrd_end)
{
	int err;
	char	*s;
	phys_addr_t initrd_high;
	int	initrd_copy_to_ram = 1;

	s = env_get("initrd_high");
	if (s) {
		/* a value of "no" or a similar string will act like 0,
		 * turning the "load high" feature off. This is intentional.
		 */
		initrd_high = hextoul(s, NULL);
		if (initrd_high == ~0UL)
			initrd_copy_to_ram = 0;
	} else {
		initrd_high = env_get_bootm_mapsize() + env_get_bootm_low();
	}

	debug("## initrd_high = 0x%llx, copy_to_ram = %d\n",
	      (u64)initrd_high, initrd_copy_to_ram);

	if (rd_data) {
		if (!initrd_copy_to_ram) {	/* zero-copy ramdisk support */
			phys_addr_t initrd_addr;

			debug("   in-place initrd\n");
			*initrd_start = rd_data;
			*initrd_end = rd_data + rd_len;
			initrd_addr = (phys_addr_t)rd_data;
			err = lmb_alloc_mem(LMB_MEM_ALLOC_ADDR, 0, &initrd_addr,
					    rd_len, LMB_NONE);
			if (err) {
				puts("in-place initrd alloc failed\n");
				goto error;
			}
		} else {
			enum lmb_mem_type type = initrd_high ?
				LMB_MEM_ALLOC_MAX : LMB_MEM_ALLOC_ANY;

			err = lmb_alloc_mem(type, 0x1000, &initrd_high, rd_len,
					    LMB_NONE);
			if (err) {
				puts("ramdisk - allocation error\n");
				goto error;
			}

			*initrd_start = (ulong)initrd_high;
			bootstage_mark(BOOTSTAGE_ID_COPY_RAMDISK);

			*initrd_end = *initrd_start + rd_len;
			printf("   Loading Ramdisk to %08lx, end %08lx ... ",
			       *initrd_start, *initrd_end);

			memmove_wd((void *)*initrd_start,
				   (void *)rd_data, rd_len, CHUNKSZ);

			/*
			 * Ensure the image is flushed to memory to handle
			 * AMP boot scenarios in which we might not be
			 * HW cache coherent
			 */
			if (IS_ENABLED(CONFIG_MP)) {
				flush_cache((unsigned long)*initrd_start,
					    ALIGN(rd_len, ARCH_DMA_MINALIGN));
			}
			puts("OK\n");
		}
	} else {
		*initrd_start = 0;
		*initrd_end = 0;
	}
	debug("   ramdisk load start = 0x%08lx, ramdisk load end = 0x%08lx\n",
	      *initrd_start, *initrd_end);

	return 0;

error:
	return -1;
}
int boot_relocate_fdt(char **of_flat_tree, ulong *of_size)
{
	u64	start, size, usable, low, mapsize;
	void	*fdt_blob = *of_flat_tree;
	void	*of_start = NULL;
	char	*fdt_high;
	ulong	of_len = 0;
	int	bank;
	int	err;
	int	disable_relocation = 0;
	phys_addr_t addr;

	/* nothing to do */
	if (*of_size == 0)
		return 0;

	if (fdt_check_header(fdt_blob) != 0) {
		fdt_error("image is not a fdt");
		goto error;
	}

	/* position on a 4K boundary before the alloc_current */
	/* Pad the FDT by a specified amount */
	of_len = *of_size + CONFIG_SYS_FDT_PAD;

	/* If fdt_high is set use it to select the relocation address */
	fdt_high = env_get("fdt_high");
	if (fdt_high) {
		ulong high_addr = hextoul(fdt_high, NULL);

		if (high_addr == ~0UL) {
			/* All ones means use fdt in place */
			of_start = fdt_blob;
			addr = map_to_sysmem(fdt_blob);
			printf("WARNING:\n"
			       "The 'fdt_high' environment variable is set to ~0. This is known to cause\n"
			       "boot failures due to placement of DT at non-8-byte-aligned addresses.\n"
			       "This system will likely fail to boot. Unset the 'fdt_high' environment\n"
			       "variable and submit a fix upstream.\n");

			err = lmb_alloc_mem(LMB_MEM_ALLOC_ADDR, 0, &addr,
					    of_len, LMB_NONE);
			if (err) {
				printf("Failed to reserve memory for fdt at %#llx\n",
				       (u64)addr);
				goto error;
			}

			disable_relocation = 1;
		} else {
			enum lmb_mem_type type = high_addr ?
				LMB_MEM_ALLOC_MAX : LMB_MEM_ALLOC_ANY;

			addr = high_addr;
			err = lmb_alloc_mem(type, 0x1000, &addr, of_len,
					    LMB_NONE);
			if (err) {
				puts("Failed to allocate memory for Device Tree relocation\n");
				goto error;
			}
			of_start = map_sysmem(addr, of_len);
		}
	} else {
		mapsize = env_get_bootm_mapsize();
		low = env_get_bootm_low();
		of_start = NULL;

		for (bank = 0; bank < CONFIG_NR_DRAM_BANKS; bank++) {
			start = gd->dram[bank].start;
			size = gd->dram[bank].size;

			/* DRAM bank addresses are too low, skip it. */
			if (start + size < low)
				continue;

			/*
			 * At least part of this DRAM bank is usable, try
			 * using the DRAM bank up to 'usable' address limit
			 * for LMB allocation.
			 */
			usable = min(start + size, low + mapsize);
			addr = usable;
			err = lmb_alloc_mem(LMB_MEM_ALLOC_MAX, 0x1000,
					    &addr, of_len, LMB_NONE);
			if (!err) {
				of_start = map_sysmem(addr, of_len);
				/* Allocation succeeded, use this block. */
				if (of_start)
					break;
			}

			/*
			 * Reduce the mapping size in the next bank
			 * by the size of attempt in current bank.
			 */
			mapsize -= usable - max(start, low);
			if (!mapsize)
				break;
		}
	}

	if (of_start == NULL) {
		puts("device tree - allocation error\n");
		goto error;
	}

	if (disable_relocation) {
		/*
		 * We assume there is space after the existing fdt to use
		 * for padding
		 */
		fdt_set_totalsize(of_start, of_len);
		printf("   Using Device Tree in place at %p, end %p\n",
		       of_start, of_start + of_len - 1);
	} else {
		debug("## device tree at %p ... %p (len=%ld [0x%lX])\n",
		      fdt_blob, fdt_blob + *of_size - 1, of_len, of_len);

		printf("   Loading Device Tree to %p, end %p ... ",
		       of_start, of_start + of_len - 1);

		err = fdt_open_into(fdt_blob, of_start, of_len);
		if (err != 0) {
			fdt_error("fdt move failed");
			goto error;
		}
		puts("OK\n");
	}

	*of_flat_tree = of_start;
	*of_size = of_len;

	if (IS_ENABLED(CONFIG_CMD_FDT))
		set_working_fdt_addr(map_to_sysmem(*of_flat_tree));
	return 0;

error:
	return 1;
}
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
