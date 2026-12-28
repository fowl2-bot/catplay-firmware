/*
 * Host unit test for the V851SE A/B FIT slot fallback helper in
 * meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/0065-sunxi-ab-fit-slot-fallback.patch.
 *
 * Expects SUNXI_AB_BOOT_INC to point to a header containing the exact
 * `struct sunxi_ab_boot_ops` and `sunxi_ab_boot_run()` lines extracted
 * from patch 0065 (or run via tools/v851se-ab-boot-test/run_test.py).
 */
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

typedef unsigned long ulong;

#ifndef SUNXI_AB_BOOT_INC
#error "Define SUNXI_AB_BOOT_INC to the extracted C helper file"
#endif
#include SUNXI_AB_BOOT_INC

struct stub_state {
	int stop_calls;
	int rearm_calls;
	int recover_calls;
	int read_calls;
	int boot_calls;
	int env_calls;
	char read_order[4][16];
	int read_rc[2];
	int boot_rc[2];
	int boot_idx;
	bool wdt_stopped;
	bool saw_rearm_before_boot;
	bool saw_stop_before_read[2];
	char verify_val[16];
};

static struct stub_state g_state;

static int stub_stop_wdt(void)
{
	g_state.stop_calls++;
	g_state.wdt_stopped = true;
	return 0;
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
	}
	return 0;
}

static int stub_read_slot(const char *part, ulong addr, ulong size)
{
	int idx = g_state.read_calls;

	assert(addr == 0x41000000UL);
	assert(size == 0x01000000UL);
	assert(idx < 2);
	g_state.saw_stop_before_read[idx] = g_state.wdt_stopped;
	strncpy(g_state.read_order[idx], part, sizeof(g_state.read_order[idx]) - 1);
	g_state.read_order[idx][sizeof(g_state.read_order[idx]) - 1] = '\0';
	g_state.read_calls++;
	return g_state.read_rc[idx];
}

static int stub_boot_fit(ulong addr)
{
	int slot_idx = g_state.read_calls - 1;

	assert(addr == 0x41000000UL);
	assert(slot_idx >= 0 && slot_idx < 2);
	if (!g_state.wdt_stopped)
		g_state.saw_rearm_before_boot = true;
	g_state.boot_calls++;
	return g_state.boot_rc[slot_idx];
}

static void stub_print(const char *msg)
{
	(void)msg;
}

static void stub_recover(void)
{
	g_state.recover_calls++;
}

static int run_case(int r0, int b0, int r1, int b1, bool rearm_wdt)
{
	static const char *const slots[] = { "fit_a", "fit_b" };
	static const struct sunxi_ab_boot_ops ops = {
		.stop_wdt = stub_stop_wdt,
		.rearm_wdt = stub_rearm_wdt,
		.set_env = stub_set_env,
		.read_slot = stub_read_slot,
		.boot_fit = stub_boot_fit,
		.print = stub_print,
		.recover = stub_recover,
	};

	memset(&g_state, 0, sizeof(g_state));
	g_state.read_rc[0] = r0;
	g_state.read_rc[1] = r1;
	g_state.boot_rc[0] = b0;
	g_state.boot_rc[1] = b1;
	return sunxi_ab_boot_run(&ops, slots, 2, 0x41000000UL, 0x01000000UL, rearm_wdt);
}

int main(void)
{
	/* Case 1: fit_a reads and boots cleanly -> fit_b never touched, no recovery. */
	assert(run_case(0, 0, 0, 0, false) == 0);
	assert(g_state.read_calls == 1 && strcmp(g_state.read_order[0], "fit_a") == 0);
	assert(g_state.boot_calls == 1 && g_state.recover_calls == 0);
	assert(g_state.stop_calls == 1 && g_state.rearm_calls == 0);
	assert(strcmp(g_state.verify_val, "yes") == 0);
	assert(g_state.saw_stop_before_read[0]);

	/* Case 2: fit_a read fails -> falls through to fit_b and boots. */
	assert(run_case(-1, 0, 0, 0, false) == 0);
	assert(g_state.read_calls == 2);
	assert(strcmp(g_state.read_order[0], "fit_a") == 0);
	assert(strcmp(g_state.read_order[1], "fit_b") == 0);
	assert(g_state.boot_calls == 1 && g_state.recover_calls == 0);

	/* Case 3: Hush bug regression! fit_a reads OK, bootm fails -> MUST try fit_b. */
	assert(run_case(0, -1, 0, 0, false) == 0);
	assert(g_state.read_calls == 2);
	assert(strcmp(g_state.read_order[0], "fit_a") == 0);
	assert(strcmp(g_state.read_order[1], "fit_b") == 0);
	assert(g_state.boot_calls == 2 && g_state.recover_calls == 0);

	/* Case 4: rearm_wdt=true -> WDT stopped before fit_a read, rearmed before bootm,
	 * and stopped AGAIN before fit_b read after fit_a bootm fails! */
	assert(run_case(0, -1, 0, 0, true) == 0);
	assert(g_state.stop_calls == 2 && g_state.rearm_calls == 2);
	assert(g_state.saw_stop_before_read[0] && g_state.saw_stop_before_read[1]);
	assert(g_state.saw_rearm_before_boot);
	assert(g_state.recover_calls == 0);

	/* Case 5: double read failure -> FEL recovery exactly once. */
	assert(run_case(-1, 0, -1, 0, false) == -1);
	assert(g_state.boot_calls == 0 && g_state.recover_calls == 1);

	/* Case 6: fit_a bootm fail + fit_b read fail -> FEL recovery exactly once. */
	assert(run_case(0, -1, -1, 0, false) == -1);
	assert(g_state.boot_calls == 1 && g_state.recover_calls == 1);

	/* Case 7: fit_a read fail + fit_b bootm fail -> FEL recovery exactly once. */
	assert(run_case(-1, 0, 0, -1, false) == -1);
	assert(g_state.boot_calls == 1 && g_state.recover_calls == 1);

	/* Case 8: double bootm failure -> FEL recovery exactly once. */
	assert(run_case(0, -1, 0, -1, false) == -1);
	assert(g_state.boot_calls == 2 && g_state.recover_calls == 1);

	puts("v851se-ab-boot-test: 8/8 cases PASS");
	return 0;
}
