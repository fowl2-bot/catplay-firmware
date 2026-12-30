/*
 * Host unit test for the V851SE A/B FIT slot fallback helper in
 * meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/0065-sunxi-ab-fit-slot-fallback.patch.
 */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef unsigned long ulong;
typedef uint32_t u32;

#ifndef SUNXI_AB_BOOT_INC
#error "Define SUNXI_AB_BOOT_INC to the extracted C helper file"
#endif
#include SUNXI_AB_BOOT_INC

#ifndef SUNXI_AB_BOOTARGS_INC
#error "Define SUNXI_AB_BOOTARGS_INC to the extracted bootargs-format helper"
#endif
#include SUNXI_AB_BOOTARGS_INC

#define PAGE_SIZE 2048UL
#define SLOT_MAX  0x01000000UL
#define LOAD_ADDR 0x42000000UL

struct slot_cfg {
	int hdr_rc;
	u32 magic;
	u32 totalsize;
	ulong bad_block_offset; /* 0 = no bad block; otherwise fail reads reaching >= offset */
	int boot_rc;
};

#define MAX_LMB_REGIONS 8

struct lmb_rgn_stub {
	ulong base;
	ulong size;
	u32 flags;
};

struct stub_state {
	int stop_calls;
	int stop_rc;
	int rearm_calls;
	int recover_calls;
	int read_calls;
	int boot_calls;
	int env_calls;
	int warn_calls;
	int lmb_save_calls;
	int lmb_restore_calls;
	int last_boot_rc[2];
	bool simulate_lmb;
	struct lmb_rgn_stub lmb_used[MAX_LMB_REGIONS];
	int lmb_used_count;
	struct lmb_rgn_stub lmb_snap[MAX_LMB_REGIONS];
	int lmb_snap_count;
	char slot_order[4][16];
	int slot_order_len;
	ulong last_read_size[2];
	bool wdt_stopped;
	bool saw_rearm_before_boot;
	bool saw_stop_before_slot[2];
	char verify_val[16];
	char initrd_high_val[16];
	char fdt_high_val[16];
	char bootm_low_val[16];
	char bootm_size_val[16];
	char bootm_mapsize_val[16];
	struct slot_cfg cfg[2];
	const char *cur_slot;
};

static struct stub_state g_state;

static int slot_index(const char *part)
{
	return strcmp(part, "fit_a") == 0 ? 0 : 1;
}

static int stub_stop_wdt(void)
{
	g_state.stop_calls++;
	g_state.wdt_stopped = true;
	return g_state.stop_rc;
}

static int stub_rearm_wdt(void)
{
	g_state.rearm_calls++;
	g_state.wdt_stopped = false;
	return 0;
}

static int stub_set_env(const char *name, const char *value)
{
	g_state.env_calls++;
	if (strcmp(name, "verify") == 0) {
		strncpy(g_state.verify_val, value, sizeof(g_state.verify_val) - 1);
		g_state.verify_val[sizeof(g_state.verify_val) - 1] = '\0';
	} else if (strcmp(name, "initrd_high") == 0) {
		strncpy(g_state.initrd_high_val, value, sizeof(g_state.initrd_high_val) - 1);
		g_state.initrd_high_val[sizeof(g_state.initrd_high_val) - 1] = '\0';
	} else if (strcmp(name, "fdt_high") == 0) {
		strncpy(g_state.fdt_high_val, value, sizeof(g_state.fdt_high_val) - 1);
		g_state.fdt_high_val[sizeof(g_state.fdt_high_val) - 1] = '\0';
	} else if (strcmp(name, "bootm_low") == 0) {
		strncpy(g_state.bootm_low_val, value, sizeof(g_state.bootm_low_val) - 1);
		g_state.bootm_low_val[sizeof(g_state.bootm_low_val) - 1] = '\0';
	} else if (strcmp(name, "bootm_size") == 0) {
		strncpy(g_state.bootm_size_val, value, sizeof(g_state.bootm_size_val) - 1);
		g_state.bootm_size_val[sizeof(g_state.bootm_size_val) - 1] = '\0';
	} else if (strcmp(name, "bootm_mapsize") == 0) {
		strncpy(g_state.bootm_mapsize_val, value, sizeof(g_state.bootm_mapsize_val) - 1);
		g_state.bootm_mapsize_val[sizeof(g_state.bootm_mapsize_val) - 1] = '\0';
	}
	return 0;
}

static int stub_read_slot(const char *part, ulong addr, ulong size)
{
	int idx = slot_index(part);

	assert(addr == LOAD_ADDR);
	assert(size % PAGE_SIZE == 0);
	assert(size <= SLOT_MAX);
	g_state.cur_slot = part;
	if (g_state.slot_order_len == 0 ||
	    strcmp(g_state.slot_order[g_state.slot_order_len - 1], part) != 0) {
		g_state.saw_stop_before_slot[g_state.slot_order_len] = g_state.wdt_stopped;
		strncpy(g_state.slot_order[g_state.slot_order_len], part, 15);
		g_state.slot_order_len++;
	}
	g_state.read_calls++;
	g_state.last_read_size[idx] = size;

	if (size == PAGE_SIZE && g_state.cfg[idx].hdr_rc != 0)
		return g_state.cfg[idx].hdr_rc;
	if (g_state.cfg[idx].bad_block_offset != 0 &&
	    size > g_state.cfg[idx].bad_block_offset)
		return -1;
	return 0;
}

static u32 stub_read_be32(ulong addr)
{
	int idx = slot_index(g_state.cur_slot);

	if (addr == LOAD_ADDR)
		return g_state.cfg[idx].magic;
	assert(addr == LOAD_ADDR + 4);
	return g_state.cfg[idx].totalsize;
}

static int stub_lmb_reserve(ulong base, ulong size, u32 flags)
{
	ulong end = base + size;

	for (int i = 0; i < g_state.lmb_used_count; i++) {
		ulong r_start = g_state.lmb_used[i].base;
		ulong r_end = r_start + g_state.lmb_used[i].size;
		if (base < r_end && end > r_start)
			return -EEXIST;
	}
	assert(g_state.lmb_used_count < MAX_LMB_REGIONS);
	g_state.lmb_used[g_state.lmb_used_count].base = base;
	g_state.lmb_used[g_state.lmb_used_count].size = size;
	g_state.lmb_used[g_state.lmb_used_count].flags = flags;
	g_state.lmb_used_count++;
	return 0;
}

static int stub_save_lmb(void)
{
	g_state.lmb_save_calls++;
	memcpy(g_state.lmb_snap, g_state.lmb_used, sizeof(g_state.lmb_used));
	g_state.lmb_snap_count = g_state.lmb_used_count;
	return 0;
}

static int stub_restore_lmb(void)
{
	g_state.lmb_restore_calls++;
	memcpy(g_state.lmb_used, g_state.lmb_snap, sizeof(g_state.lmb_used));
	g_state.lmb_used_count = g_state.lmb_snap_count;
	return 0;
}

static int stub_boot_fit(ulong addr)
{
	int idx = slot_index(g_state.cur_slot);
	int rc;

	assert(addr == LOAD_ADDR);
	if (!g_state.wdt_stopped)
		g_state.saw_rearm_before_boot = true;
	g_state.boot_calls++;
	if (g_state.simulate_lmb) {
		/* Model bootm_load_os + boot_ramdisk_high + boot_relocate_fdt
		 * reserving OS/ramdisk/FDT in global lmb.used_mem. */
		rc = stub_lmb_reserve(0x40008000UL, 0x003889f8UL, 0);
		if (rc != 0) {
			g_state.last_boot_rc[idx] = rc;
			return rc;
		}
		rc = stub_lmb_reserve(0x417c3000UL, 0x0083d000UL, 0);
		if (rc != 0) {
			g_state.last_boot_rc[idx] = rc;
			return rc;
		}
		rc = stub_lmb_reserve(0x417b7000UL, 0x0000b120UL, 0);
		if (rc != 0) {
			g_state.last_boot_rc[idx] = rc;
			return rc;
		}
	}
	g_state.last_boot_rc[idx] = g_state.cfg[idx].boot_rc;
	return g_state.cfg[idx].boot_rc;
}

static void stub_print(const char *msg)
{
	if (strstr(msg, "warning:") != NULL)
		g_state.warn_calls++;
}

static void stub_recover(void)
{
	g_state.recover_calls++;
}

static int run_case_lmb(struct slot_cfg a, struct slot_cfg b, bool rearm_wdt,
			int stop_rc, bool wire_lmb_ops)
{
	static const char *const slots[] = { "fit_a", "fit_b" };
	struct sunxi_ab_boot_ops ops = {
		.stop_wdt = stub_stop_wdt,
		.rearm_wdt = stub_rearm_wdt,
		.set_env = stub_set_env,
		.read_slot = stub_read_slot,
		.read_be32 = stub_read_be32,
		.boot_fit = stub_boot_fit,
		.save_lmb = wire_lmb_ops ? stub_save_lmb : NULL,
		.restore_lmb = wire_lmb_ops ? stub_restore_lmb : NULL,
		.print = stub_print,
		.recover = stub_recover,
	};

	memset(&g_state, 0, sizeof(g_state));
	g_state.cfg[0] = a;
	g_state.cfg[1] = b;
	g_state.stop_rc = stop_rc;
	g_state.simulate_lmb = true;
	/* Pre-reserve U-Boot proper + stack region (LMB_NOOVERWRITE). */
	assert(stub_lmb_reserve(0x43c84400UL, 0x0037bc00UL, 4U) == 0);
	return sunxi_ab_boot_run(&ops, slots, 2, LOAD_ADDR, PAGE_SIZE, SLOT_MAX, rearm_wdt);
}

static int run_case(struct slot_cfg a, struct slot_cfg b, bool rearm_wdt, int stop_rc)
{
	return run_case_lmb(a, b, rearm_wdt, stop_rc, true);
}

static struct slot_cfg good_slot(u32 totalsize, int boot_rc)
{
	struct slot_cfg s = {
		.hdr_rc = 0,
		.magic = SUNXI_AB_FDT_MAGIC,
		.totalsize = totalsize,
		.bad_block_offset = 0,
		.boot_rc = boot_rc,
	};
	return s;
}

static void test_bootargs_evidence(void)
{
	char out[128];

	/* Existing bootargs are preserved; stale evidence tokens are replaced. */
	assert(sunxi_ab_format_bootargs(
		       "console=ttyS0,115200  root=/dev/initrd\tquiet c2a.boot_slot=fit_b c2a.boot_fallback=1",
		       SUNXI_AB_BOOT_SLOT_A, out, sizeof(out)) == 0);
	assert(strcmp(out,
		      "console=ttyS0,115200 root=/dev/initrd quiet c2a.boot_slot=fit_a c2a.boot_fallback=0 c2a.image_integrity=verified") == 0);

	/* Fallback boot records fit_b and fallback=1. */
	assert(sunxi_ab_format_bootargs("console=ttyS0 c2a.boot_slot=fit_a",
					SUNXI_AB_BOOT_SLOT_B, out, sizeof(out)) == 0);
	assert(strcmp(out, "console=ttyS0 c2a.boot_slot=fit_b c2a.boot_fallback=1 c2a.image_integrity=verified") == 0);

	/* NULL/empty base still records direct slot evidence only. */
	assert(sunxi_ab_format_bootargs(NULL, SUNXI_AB_BOOT_SLOT_A,
					out, sizeof(out)) == 0);
	assert(strcmp(out, "c2a.boot_slot=fit_a c2a.boot_fallback=0 c2a.image_integrity=verified") == 0);
	assert(sunxi_ab_format_bootargs("", SUNXI_AB_BOOT_SLOT_A,
					out, sizeof(out)) == 0);
	assert(strcmp(out, "c2a.boot_slot=fit_a c2a.boot_fallback=0 c2a.image_integrity=verified") == 0);

	/* Unknown/NONE strips stale evidence and appends no new marker. */
	assert(sunxi_ab_format_bootargs("console=ttyS0 c2a.boot_slot=fit_b",
					SUNXI_AB_BOOT_SLOT_NONE, out, sizeof(out)) == 0);
	assert(strcmp(out, "console=ttyS0") == 0);

	/* Prefix collisions are not treated as our evidence tokens. */
	assert(sunxi_ab_format_bootargs("c2a.boot_slot_extra=1 c2a.boot_fallback_extra=1",
					SUNXI_AB_BOOT_SLOT_A, out, sizeof(out)) == 0);
	assert(strcmp(out, "c2a.boot_slot_extra=1 c2a.boot_fallback_extra=1 c2a.boot_slot=fit_a c2a.boot_fallback=0 c2a.image_integrity=verified") == 0);

	/* Empty output buffer and too-small/overflowing buffers fail closed. */
	assert(sunxi_ab_format_bootargs("console=ttyS0", SUNXI_AB_BOOT_SLOT_A,
					out, 0) == -1);
	assert(sunxi_ab_format_bootargs("console=ttyS0", SUNXI_AB_BOOT_SLOT_A,
					out, 10) == -1);
	assert(sunxi_ab_format_bootargs("console=ttyS0", SUNXI_AB_BOOT_SLOT_A,
					out, sizeof("c2a.boot_slot=fit_a c2a.boot_fallback=0 c2a.image_integrity=verified")) == -1);
	assert(sunxi_ab_format_bootargs("console=ttyS0", SUNXI_AB_BOOT_SLOT_A,
					out, sizeof("console=ttyS0 c2a.boot_slot=fit_a c2a.boot_fallback=0 c2a.image_integrity=verified")) == 0);
	assert(strcmp(out, "console=ttyS0 c2a.boot_slot=fit_a c2a.boot_fallback=0 c2a.image_integrity=verified") == 0);

	/* Slot marker maps exact partition names and clears on unknown/NULL. */
	sunxi_ab_mark_boot_slot("fit_b");
	assert(g_sunxi_ab_boot_slot == SUNXI_AB_BOOT_SLOT_B);
	assert(sunxi_ab_format_bootargs("", g_sunxi_ab_boot_slot,
					out, sizeof(out)) == 0);
	assert(strcmp(out, "c2a.boot_slot=fit_b c2a.boot_fallback=1 c2a.image_integrity=verified") == 0);
	sunxi_ab_mark_boot_slot("fit_a");
	assert(g_sunxi_ab_boot_slot == SUNXI_AB_BOOT_SLOT_A);
	sunxi_ab_mark_boot_slot("fit_c");
	assert(g_sunxi_ab_boot_slot == SUNXI_AB_BOOT_SLOT_NONE);
	sunxi_ab_mark_boot_slot(NULL);
	assert(g_sunxi_ab_boot_slot == SUNXI_AB_BOOT_SLOT_NONE);
}

int main(void)
{
	test_bootargs_evidence();
	/* 1: fit_a reads header + aligned FIT size and boots cleanly. */
	assert(run_case(good_slot(3739103U, 0), good_slot(3739103U, 0), false, 0) == 0);
	assert(g_state.slot_order_len == 1 && strcmp(g_state.slot_order[0], "fit_a") == 0);
	assert(g_state.last_read_size[0] == ((3739103UL + PAGE_SIZE - 1UL) & ~(PAGE_SIZE - 1UL)));
	assert(g_state.boot_calls == 1 && g_state.recover_calls == 0);
	assert(strcmp(g_state.verify_val, "yes") == 0);
	assert(strcmp(g_state.initrd_high_val, "42000000") == 0);
	assert(strcmp(g_state.fdt_high_val, "42000000") == 0);
	assert(strcmp(g_state.bootm_low_val, "40000000") == 0);
	assert(strcmp(g_state.bootm_size_val, "02000000") == 0);
	assert(strcmp(g_state.bootm_mapsize_val, "02000000") == 0);
	assert(g_state.saw_stop_before_slot[0]);

	/* 2: bad block in unused tail past ALIGN(totalsize, 2048) MUST NOT fail fit_a! */
	{
		struct slot_cfg a = good_slot(4000000U, 0);
		a.bad_block_offset = 0x00800000UL; /* 8 MiB bad block inside 16 MiB slot */
		assert(run_case(a, good_slot(4000000U, 0), false, 0) == 0);
		assert(g_state.slot_order_len == 1 && strcmp(g_state.slot_order[0], "fit_a") == 0);
		assert(g_state.last_read_size[0] == ((4000000UL + PAGE_SIZE - 1UL) & ~(PAGE_SIZE - 1UL)));
	}

	/* 3: bad block inside FIT payload fails fit_a and falls back to fit_b. */
	{
		struct slot_cfg a = good_slot(4000000U, 0);
		a.bad_block_offset = 0x00200000UL;
		assert(run_case(a, good_slot(4000000U, 0), false, 0) == 0);
		assert(g_state.slot_order_len == 2);
		assert(strcmp(g_state.slot_order[0], "fit_a") == 0);
		assert(strcmp(g_state.slot_order[1], "fit_b") == 0);
		assert(g_state.boot_calls == 1 && g_state.recover_calls == 0);
	}

	/* 4: Hush bug regression: fit_a reads OK, bootm fails -> MUST try fit_b. */
	assert(run_case(good_slot(3000000U, -1), good_slot(3000000U, 0), false, 0) == 0);
	assert(g_state.slot_order_len == 2 && g_state.boot_calls == 2 && g_state.recover_calls == 0);

	/* 5: rearm_wdt=true stops WDT again before fit_b read. */
	assert(run_case(good_slot(3000000U, -1), good_slot(3000000U, 0), true, 0) == 0);
	assert(g_state.stop_calls == 2 && g_state.rearm_calls == 2);
	assert(g_state.saw_stop_before_slot[0] && g_state.saw_stop_before_slot[1]);
	assert(g_state.saw_rearm_before_boot);

	/* 6: corrupt magic in fit_a -> skips payload read, boots fit_b. */
	{
		struct slot_cfg a = good_slot(3000000U, 0);
		a.magic = 0xdeadbeefU;
		assert(run_case(a, good_slot(3000000U, 0), false, 0) == 0);
		assert(g_state.last_read_size[0] == PAGE_SIZE);
		assert(g_state.slot_order_len == 2 && g_state.boot_calls == 1);
	}

	/* 7: oversized totalsize > slot max -> rejected without full read, boots fit_b. */
	assert(run_case(good_slot(SLOT_MAX + 1U, 0), good_slot(3000000U, 0), false, 0) == 0);
	assert(g_state.last_read_size[0] == PAGE_SIZE && g_state.slot_order_len == 2);

	/* 8: tiny totalsize < FDT header -> rejected, boots fit_b. */
	assert(run_case(good_slot(16U, 0), good_slot(3000000U, 0), false, 0) == 0);
	assert(g_state.last_read_size[0] == PAGE_SIZE && g_state.slot_order_len == 2);

	/* 9: double header read failure -> FEL recovery exactly once. */
	{
		struct slot_cfg bad = { .hdr_rc = -1, .magic = SUNXI_AB_FDT_MAGIC, .totalsize = 4096U };
		assert(run_case(bad, bad, false, 0) == -1);
		assert(g_state.boot_calls == 0 && g_state.recover_calls == 1);
	}

	/* 10: double bootm failure -> FEL recovery exactly once. */
	assert(run_case(good_slot(4096U, -1), good_slot(4096U, -1), false, 0) == -1);
	assert(g_state.boot_calls == 2 && g_state.recover_calls == 1);

	/* 11: DM stop_wdt() failure emits warning and still boots fit_a. */
	assert(run_case(good_slot(4096U, 0), good_slot(4096U, 0), false, -1) == 0);
	assert(g_state.warn_calls == 1 && g_state.boot_calls == 1 && g_state.recover_calls == 0);

	/* 12: tiny FIT fitting in a single page performs exactly 1 read. */
	assert(run_case(good_slot(1024U, 0), good_slot(1024U, 0), false, 0) == 0);
	assert(g_state.read_calls == 1 && g_state.last_read_size[0] == PAGE_SIZE);

	/* 13: reproduce review 1512 LMB leak without save/restore: fit_a fails
	 * after BOOTM_STATE_LOADOS -> fit_b fails with -EEXIST -> FEL recovery. */
	assert(run_case_lmb(good_slot(3000000U, -1), good_slot(3000000U, 0),
			    false, 0, false) == -1);
	assert(g_state.boot_calls == 2 && g_state.last_boot_rc[1] == -EEXIST);
	assert(g_state.recover_calls == 1);

	/* 14: with save_lmb/restore_lmb wired in: fit_a post-LOADOS failure
	 * restores LMB (keeping U-Boot's LMB_NOOVERWRITE region intact), so
	 * fit_b allocates OS/ramdisk/FDT cleanly and boots. */
	assert(run_case_lmb(good_slot(3000000U, -1), good_slot(3000000U, 0),
			    false, 0, true) == 0);
	assert(g_state.lmb_save_calls == 1 && g_state.lmb_restore_calls == 1);
	assert(g_state.last_boot_rc[0] == -1 && g_state.last_boot_rc[1] == 0);
	assert(g_state.lmb_used[0].base == 0x43c84400UL &&
	       g_state.lmb_used[0].size == 0x0037bc00UL &&
	       g_state.lmb_used[0].flags == 4U);
	assert(g_state.recover_calls == 0);

	puts("v851se-ab-boot-test: 14/14 cases PASS");
	return 0;
}
