/*
 * Host unit test for the V851SE A/B slot MTD read helper in
 * meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/0067-sunxi-ab-boot-fel-guard.patch.
 *
 * Models U-Boot cmd/mtd.c's bad-block skipping/compaction semantics and
 * verifies that the direct MTD loop keeps the physical read offset and the
 * compacted destination exact while re-arming the watchdog per bounded chunk.
 */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef unsigned long ulong;
typedef unsigned char u_char;
typedef uint32_t u32;
typedef unsigned long long u64;
typedef long long loff_t;
typedef unsigned long phys_addr_t;

struct mtd_oob_ops {
	unsigned int mode;
	size_t len;
	size_t retlen;
	size_t ooblen;
	size_t oobretlen;
	uint32_t ooboffs;
	uint8_t *datbuf;
	uint8_t *oobbuf;
};

struct mtd_info {
	u64 size;
	u32 erasesize;
	u32 writesize;
};

#define MTD_OPS_AUTO_OOB 1
#define IS_ERR_OR_NULL(ptr) ((ptr) == NULL)

static int mtd_probe_devices(void);
static struct mtd_info *get_mtd_device_nm(const char *name);
static void put_mtd_device(struct mtd_info *mtd);
static int mtd_block_isbad(struct mtd_info *mtd, loff_t ofs);
static int mtd_read_oob(struct mtd_info *mtd, loff_t from,
			struct mtd_oob_ops *ops);
static void *map_sysmem(phys_addr_t paddr, unsigned long len);
static void unmap_sysmem(const void *vaddr);
static void sunxi_fel_boot_watchdog(void);

#ifndef SUNXI_AB_READ_INC
#error "Define SUNXI_AB_READ_INC to the extracted C read helper file"
#endif
#include SUNXI_AB_READ_INC

#define BLOCK_BYTES 131072u
#define PAGE_BYTES 2048u
#define TEST_BLOCKS 8u

static struct mtd_info g_mtd;
static uint8_t g_backing[TEST_BLOCKS * BLOCK_BYTES];
static bool g_bad[TEST_BLOCKS];
static bool g_good_name;
static int g_probe_calls;
static int g_watchdog_calls;
static int g_read_calls;
static int g_put_calls;
static int g_map_ok;
static int g_unmap_ok;
static const char *g_expected_part;
static int g_read_err_page = -1;
static int g_read_err = 0;
static int g_read_short_page = -1;
static int g_isbad_fail_block = -1;

static void page_pattern(uint8_t *dst, uint32_t physical_page)
{
	uint32_t i;
	for (i = 0; i < PAGE_BYTES; i += 4) {
		uint32_t v = physical_page * 2654435761u + i * 2246822519u;
		dst[i + 0] = (uint8_t)(v >> 24);
		dst[i + 1] = (uint8_t)(v >> 16);
		dst[i + 2] = (uint8_t)(v >> 8);
		dst[i + 3] = (uint8_t)v;
	}
}

static void reset_model(void)
{
	uint32_t pg;
	memset(&g_mtd, 0, sizeof(g_mtd));
	memset(g_bad, 0, sizeof(g_bad));
	g_mtd.size = (u64)TEST_BLOCKS * BLOCK_BYTES;
	g_mtd.erasesize = BLOCK_BYTES;
	g_mtd.writesize = PAGE_BYTES;
	for (pg = 0; pg < TEST_BLOCKS * (BLOCK_BYTES / PAGE_BYTES); pg++)
		page_pattern(g_backing + (size_t)pg * PAGE_BYTES, pg);
	g_good_name = true;
	g_probe_calls = 0;
	g_watchdog_calls = 0;
	g_read_calls = 0;
	g_put_calls = 0;
	g_map_ok = 0;
	g_unmap_ok = 0;
	g_expected_part = "fit_a";
	g_sunxi_ab_boot_slot = SUNXI_AB_BOOT_SLOT_NONE;
	g_read_err_page = -1;
	g_read_err = 0;
	g_read_short_page = -1;
	g_isbad_fail_block = -1;
}

static int mtd_probe_devices(void)
{
	g_probe_calls++;
	return 0;
}

static struct mtd_info *get_mtd_device_nm(const char *name)
{
	if (!g_good_name || strcmp(name, g_expected_part) != 0)
		return NULL;
	return &g_mtd;
}

static void put_mtd_device(struct mtd_info *mtd)
{
	assert(mtd == &g_mtd);
	g_put_calls++;
}

static int mtd_block_isbad(struct mtd_info *mtd, loff_t ofs)
{
	uint32_t block;

	assert(mtd == &g_mtd);
	if (ofs < 0 || (u64)ofs > mtd->size)
		return -EINVAL;
	if ((u64)ofs == mtd->size)
		return 0;
	block = (uint32_t)((u64)ofs / mtd->erasesize);
	if (g_isbad_fail_block >= 0 && (int)block == g_isbad_fail_block)
		return -EIO;
	return g_bad[block] ? 1 : 0;
}

static int mtd_read_oob(struct mtd_info *mtd, loff_t from,
			struct mtd_oob_ops *ops)
{
	uint32_t page;

	assert(mtd == &g_mtd);
	assert(ops != NULL);
	assert(ops->len == mtd->writesize);
	assert(from >= 0 && (u64)from + ops->len <= mtd->size);
	assert(!g_bad[(uint32_t)((u64)from / mtd->erasesize)]);
	page = (uint32_t)((u64)from / mtd->writesize);
	if (g_read_err_page >= 0 && page == (uint32_t)g_read_err_page) {
		if (g_read_err == -EUCLEAN) {
			memcpy(ops->datbuf, g_backing + (size_t)from, ops->len);
			ops->retlen = ops->len;
			g_read_calls++;
			return -EUCLEAN;
		}
		ops->retlen = 0;
		return g_read_err;
	}
	if (g_read_short_page >= 0 && page == (uint32_t)g_read_short_page) {
		memcpy(ops->datbuf, g_backing + (size_t)from, ops->len - 1);
		ops->retlen = ops->len - 1;
		g_read_calls++;
		return 0;
	}
	memcpy(ops->datbuf, g_backing + (size_t)from, ops->len);
	ops->retlen = ops->len;
	g_read_calls++;
	return 0;
}

static void *map_sysmem(phys_addr_t paddr, unsigned long len)
{
	assert(len > 0);
	g_map_ok = 1;
	return (void *)(uintptr_t)paddr;
}

static void unmap_sysmem(const void *vaddr)
{
	assert(vaddr != NULL);
	g_unmap_ok = 1;
}

static void sunxi_fel_boot_watchdog(void)
{
	g_watchdog_calls++;
}

static void expected_compacted(uint8_t *dst, const uint32_t *blocks,
			       size_t block_count)
{
	size_t i;
	for (i = 0; i < block_count; i++) {
		memcpy(dst + i * BLOCK_BYTES,
		       g_backing + (size_t)blocks[i] * BLOCK_BYTES,
		       BLOCK_BYTES);
	}
}

int main(void)
{
	static uint8_t out[TEST_BLOCKS * BLOCK_BYTES];
	static uint8_t expected[TEST_BLOCKS * BLOCK_BYTES];
	const uint32_t compacted[3] = {0, 2, 3};

	/* 1: bad block 1 inside 384 KiB read is skipped without shift/duplication. */
	reset_model();
	g_bad[1] = true;
	memset(out, 0xA5, sizeof(out));
	expected_compacted(expected, compacted, 3);
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  3u * BLOCK_BYTES, true) == 0);
	assert(memcmp(out, expected, 3u * BLOCK_BYTES) == 0);
	assert(g_probe_calls == 1 && g_read_calls == 3u * 64u);
	assert(g_watchdog_calls == 4); /* initial chunk + bad-block entry/skip + final block */
	assert(g_map_ok && g_unmap_ok && g_put_calls == 1);
	assert(out[3u * BLOCK_BYTES] == 0xA5); /* no overrun */
	assert(g_sunxi_ab_boot_slot == SUNXI_AB_BOOT_SLOT_A);

	/* fit_b read success updates the boot-slot marker to B. */
	reset_model();
	g_expected_part = "fit_b";
	g_sunxi_ab_boot_slot = SUNXI_AB_BOOT_SLOT_A;
	assert(sunxi_ab_read_slot("fit_b", (ulong)(uintptr_t)out,
				  PAGE_BYTES, true) == 0);
	assert(g_sunxi_ab_boot_slot == SUNXI_AB_BOOT_SLOT_B);

	/* 2: header read with bad block 0 starts at first good block 1. */
	reset_model();
	g_bad[0] = true;
	memset(out, 0, sizeof(out));
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  PAGE_BYTES, true) == 0);
	assert(memcmp(out, g_backing + BLOCK_BYTES, PAGE_BYTES) == 0);
	assert(g_read_calls == 1 && g_watchdog_calls == 2); /* entry + bad-block skip */

	/* 3: consecutive leading bad blocks skip without consuming data. */
	reset_model();
	g_bad[0] = true;
	g_bad[1] = true;
	memset(out, 0, sizeof(out));
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  BLOCK_BYTES, true) == 0);
	assert(memcmp(out, g_backing + 2u * BLOCK_BYTES, BLOCK_BYTES) == 0);
	assert(g_watchdog_calls == 3); /* entry + two bad-block skips */

	/* 4: non-guard read performs the same compaction with no WDT writes. */
	reset_model();
	g_bad[1] = true;
	memset(out, 0, sizeof(out));
	expected_compacted(expected, compacted, 3);
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  3u * BLOCK_BYTES, false) == 0);
	assert(memcmp(out, expected, 3u * BLOCK_BYTES) == 0);
	assert(g_watchdog_calls == 0);

	/* 5: insufficient good blocks fails cleanly instead of reading past end. */
	reset_model();
	g_bad[1] = true;
	g_bad[2] = true;
	g_bad[3] = true;
	g_bad[4] = true;
	g_bad[5] = true;
	g_bad[6] = true;
	g_bad[7] = true;
	memset(out, 0, sizeof(out));
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  2u * BLOCK_BYTES, true) == -1);
	assert(g_read_calls == 64); /* only block 0 was good enough */
	assert(g_map_ok && g_unmap_ok && g_put_calls == 1);

	/* 6: non-page-aligned size is rejected before any read. */
	reset_model();
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  100, true) == -1);
	assert(g_read_calls == 0 && g_watchdog_calls == 0);
	assert(g_put_calls == 1 && !g_map_ok);

	/* 7: unknown partition returns failure. */
	reset_model();
	g_good_name = false;
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  PAGE_BYTES, true) == -1);
	assert(g_read_calls == 0 && g_put_calls == 0);
	assert(g_sunxi_ab_boot_slot == SUNXI_AB_BOOT_SLOT_NONE);

	/* 8: MTD read error aborts after releasing the device and mapping. */
	reset_model();
	g_read_err_page = 0;
	g_read_err = -EIO;
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  PAGE_BYTES, true) == -1);
	assert(g_read_calls == 0 && g_watchdog_calls == 1);
	assert(g_map_ok && g_unmap_ok && g_put_calls == 1);
	assert(g_sunxi_ab_boot_slot == SUNXI_AB_BOOT_SLOT_NONE);

	/* 9: -EUCLEAN on a single-page read still returns success and data. */
	reset_model();
	g_read_err_page = 0;
	g_read_err = -EUCLEAN;
	memset(out, 0, sizeof(out));
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  PAGE_BYTES, true) == 0);
	assert(memcmp(out, g_backing, PAGE_BYTES) == 0);
	assert(g_read_calls == 1 && g_watchdog_calls == 1);
	assert(g_map_ok && g_unmap_ok && g_put_calls == 1);
	assert(g_sunxi_ab_boot_slot == SUNXI_AB_BOOT_SLOT_A);

	/* 10: -EUCLEAN on the final page must not leave ret negative. */
	reset_model();
	g_read_err_page = 1;
	g_read_err = -EUCLEAN;
	memset(out, 0, sizeof(out));
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  2u * PAGE_BYTES, true) == 0);
	assert(memcmp(out, g_backing, 2u * PAGE_BYTES) == 0);
	assert(g_read_calls == 2 && g_watchdog_calls == 1);
	assert(g_map_ok && g_unmap_ok && g_put_calls == 1);

	/* 11: -EBADMSG is still a hard read failure. */
	reset_model();
	g_read_err_page = 0;
	g_read_err = -EBADMSG;
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  PAGE_BYTES, true) == -1);
	assert(g_read_calls == 0 && g_watchdog_calls == 1);
	assert(g_map_ok && g_unmap_ok && g_put_calls == 1);

	/* 12: short retlen (even with ret=0) fails closed. */
	reset_model();
	g_read_short_page = 0;
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  PAGE_BYTES, true) == -1);
	assert(g_read_calls == 1 && g_watchdog_calls == 1);
	assert(g_map_ok && g_unmap_ok && g_put_calls == 1);

	/* 13: mtd_block_isbad < 0 is a hard error, not a skip. */
	reset_model();
	g_isbad_fail_block = 0;
	assert(sunxi_ab_read_slot("fit_a", (ulong)(uintptr_t)out,
				  PAGE_BYTES, true) == -1);
	assert(g_read_calls == 0 && g_watchdog_calls == 1);
	assert(g_map_ok && g_unmap_ok && g_put_calls == 1);

	puts("v851se-ab-read-slot-test: 13/13 cases + fit_b/marker cases PASS");
	return 0;
}
