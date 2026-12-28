# V851SE A/B Slot Fallback Comparison (Issue #991)

Offline design analysis comparing mechanisms for `fit_a` / `fit_b` fallback in
U-Boot proper on the V851SE FORESEE `F35SQA001G` board. Code inside U-Boot
cannot practically be Rust, so this document compares the three realistic
options against the U-Boot tree recorded in
[`tools/v851se-nand-bringup/f35sqa001g-boot/patches/captured-from-uboot-src/UPSTREAM-REF.txt`](../tools/v851se-nand-bringup/f35sqa001g-boot/patches/captured-from-uboot-src/UPSTREAM-REF.txt):
upstream `https://github.com/u-boot/u-boot.git` (grafted HEAD
`3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7`), local baseline commit
`b6e8422840dfd37f01f688cd75b4a4c769eb7338`, local commits `6b98fd83` and
`73cd751a`, and the uncommitted `configs/f35sqa001g_yunlian_defconfig` diff
captured alongside it.

## Root bug in current `CONFIG_BOOTCOMMAND`

In the preserved `0039-f35sqa001g-spl-wdt-ddr-and-nand-boot.patch`
(`tools/v851se-nand-bringup/f35sqa001g-boot/patches/`):

```text
if mtd read fit_a 41000000 0 900000; then
    bootm 41000000#conf-1
elif mtd read fit_b 41000000 0 900000; then
    bootm 41000000#conf-1
else
    mw.l 0x07090108 0x5aa5a55a; reset
fi;
mw.l 0x07090108 0x5aa5a55a; reset
```

In U-Boot's Hush parser (`common/cli_hush.c`):
- `next_if_code` is only updated for `RES_IF` and `RES_ELIF` (lines 1905–1906),
  never for commands run inside `RES_THEN`.
- When `mtd read fit_a` succeeds (`if_code == 0`) and `bootm 41000000#conf-1`
  fails (for example, corrupt FIT or failed hash verification), `RES_ELIF`
  hits `if (rmode == RES_ELIF && !if_code) break;` (line 1819).
- **`fit_b` is never attempted** when `fit_a` reads cleanly but fails `bootm`.

## Option comparison

| Criterion | Option 1: Sequential Hush `if …; fi;` | Option 2: `BOOTCOUNT_LIMIT` + `altbootcmd` / `BOOTSTD` | Option 3: Small C helper in `board/sunxi/board.c` |
| --- | --- | --- | --- |
| **Fixes `fit_a` `bootm` failure → `fit_b`?** | Yes (independent `if …; fi;` blocks fall through on either `mtd read` or `bootm` failure). | Partial: `altbootcmd` still needs working persistent counter storage; does **not** by itself handle synchronous `bootm` failure inside a single boot without additional scripting. | Yes (explicit loop over `{"fit_a", "fit_b"}`; any read or `bootm` error advances to the next slot and then recovery). |
| **Handles post-handoff kernel hang/panic rollback?** | No (only synchronous U-Boot return codes). | Only with persistent counter across WDT reset. Current defconfig uses `CONFIG_ENV_IS_NOWHERE=y`; `boot0`, `uboot`, and `secure_storage` are read-only; RTC `GP2`/`GP3` are already used for FEL request and timed FEL window. | Not in phase 1, but trivial to add later once a free RTC GP register is verified across WDT reset. |
| **Code/size delta** | **Negative** (shorter than current `CONFIG_BOOTCOMMAND`: drops `elif`, `else`, and duplicate trailing recovery). Zero C, zero new Kconfig symbols. | Large (`BOOTSTD` / `BOOTMETH_*` or `BOOTCOUNT_LIMIT` + storage driver) against tight SPL/proper budgets and no writable env partition. | Small (~35–55 lines of C, e.g. `misc_init_r()` or a single `cmd/` entry invoked by a 1-line `bootcmd`). |
| **Parser / quoting risk** | Moderate if grown further; minimal for two fixed `if …; fi;` blocks well under `CONFIG_SYS_CBSIZE=1024`. | High (extra env/script interaction on top of Hush). | None (compiled C, no `CBSIZE` ceiling, no Hush `if_code` edge cases). |
| **Testability** | Stubbed POSIX-shell behavioural test (mirrors Hush `if/elif/fi`, not compiled U-Boot C). | Hard to test hermetically without U-Boot env/storage backend. | Directly unit-testable on host by compiling the C helper against stubbed `mtd`/`bootm`/`wdt`. |
| **Auditability** | Clear at two fixed slots; do **not** grow beyond two slots. | Heavy indirection across Kconfig/env/bootflow. | High: structured failure logs per slot and explicit WDT policy in one place. |

## Recommendation

1. **Smallest immediate fix (if keeping zero C changes right now):** Option 1 —
   replace `if …; then bootm …; elif …; then bootm …; else …; fi; …` with two
   independent `if …; fi;` blocks followed by a single recovery sequence:

   ```text
   if mtd read fit_a 41000000 0 900000; then bootm 41000000#conf-1; fi;
   if mtd read fit_b 41000000 0 900000; then bootm 41000000#conf-1; fi;
   mw.l 0x07090108 0x5aa5a55a; reset
   ```

   This is strictly **smaller** than the existing broken `CONFIG_BOOTCOMMAND`
   (preserved as draft in
   `tools/v851se-991-artifacts/f35-boot-rev2/patches/captured-from-uboot-src/uncommitted-working-tree.patch`).

2. **Preferred product architecture (when moving `f35sqa001g` boot code into the
   `v851se-yunlian` recipe):** Option 3 — a small (~40-line) C slot-selection
   helper in `board/sunxi/board.c` (or a dedicated board command) rather than
   growing the Hush script. It eliminates Hush parser edge cases, removes the
   `CBSIZE` constraint, logs explicit per-slot failure reasons, and can be
   host-unit-tested directly in C.

3. **Do not enable `BOOTSTD` or `BOOTCOUNT_ENV`** on this board until a
   writable, power-loss-safe counter location is actually verified on hardware
   (never use `secure_storage`, `boot0`, or `uboot`).

Note: Neither option is flash-tested here. Both options remain offline-only
design/prep work for issue #991.
