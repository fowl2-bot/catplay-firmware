# Phase 1–2 Adversarial Audit — CatPlay V851SE NAND Bring-Up (SPI-NAND / FEL window / Stage-N1 / BT UART2)

**Auditor:** independent review sub-agent (adversarial pass)
**Date:** 2026-11-26
**Scope enforced:** read-only review; all writes confined to `/data/workspace/catplay-nand-bringup/audit/`. No `orch` interaction, no modification of any `/data/workspace/v851se-*` tree, no live USB / `jLap` / `xfel` / hardware commands, no private backup/dump/key material opened (see §6 for the exact disclosure of what was read and executed).

**Method.** Static adversarial review of every file listed in the brief, cross-checked against the actual patched U-Boot tree at `spl-fel-window/uboot-src/`, the pinned `out/` artifacts and their `SHA256SUMS`, the disassembly in `offline-audit.log`, the AIC8800 vendor driver and the `0014` HCI patch in the allowed integration tree, and public FORESEE `F35SQA001G` data (Longsys datasheet facts as encoded upstream in Linux `drivers/mtd/nand/spi/foresee.c`, fetched read-only from the web for datasheet semantics).

---

## 0. Verdict summary

| Area | Verdict |
| --- | --- |
| SPI-NAND read-only opcode discipline (C, Python, SRAM probe) | **VERIFIED SAFE** — zero write/erase/set-feature opcodes anywhere; enforced at three independent layers |
| F35SQA001G specifics (ID `cd 71 71`, 2048+64, single plane, RDID dummy, `0x03` 1-dummy-byte framing, ECC `[5:4]` 0x20/0x30=uncorrectable) | **VERIFIED SAFE / matches upstream Linux** — with two operator-discipline warnings (W1, W3) |
| MMIO save/restore, FEL SRAM 0x28000/0x28800 collision | **VERIFIED SAFE** (minor W4 note on GCR) |
| Timed FEL window (0038): WDT constants, key, reload, stop | **VERIFIED SAFE vs. the in-tree sun20i driver** |
| Timed FEL window: GP3-retention design assumption | **BLOCKER B1** — unverified, worst case = permanent FEL-loop; must be gated on Phase-2 live confirmation before any SPL goes to flash |
| Stage-N1 PID 1 vs. an armed boot watchdog | **BLOCKER B2** — no watchdog custodian in `nand_init.c`; guaranteed 16 s reboot loop on the NAND chain if any earlier stage leaves the WDT armed |
| SPL loader geometry (4096-byte-page config) vs. real 2048+64 chip | **BLOCKER B3** — must be qualified before any write/flash step (read-only dump unaffected) |
| Blank-NAND mutation / UBI attach / `secure_storage` writability | **VERIFIED SAFE** (fail-closed attach; RO partitions verified in the built DTB) + W7 fastmap nuance |
| PID 1 COM4 hang/crash resistance | **VERIFIED SAFE** with W5 (SH child time-budget elasticity) |
| Bonus BT UART2 finding (`WIFI-BT-FIX-EVIDENCE.md` §2.2) | **CONFIRMED with one correction**: baud-mismatch mechanism verified end-to-end; the "kernel console attached to UART2" sub-claim is *not* supported by the pinned DT (see §5) |
| `bt-uart2-fix.patch.proposed` | Written, applies cleanly, compiles under dtc 1.7.2 with zero new diagnostics (see §5.4) |

---

## 1. BLOCKERS (must fix / must verify before Phase 2B/3)

### B1 — The timed FEL window's GP3-retention assumption is load-bearing and unverified; failure mode is a permanent FEL boot-loop

* **Where:** `0038-v851s-spl-5s-fel-boot-window.patch:29-34` (Kconfig help: "This requires the ROM to leave the watchdog running and the watchdog reset to preserve RTC GP3"); `spl-fel-window/README.md:13,15,34`; implementation `uboot-src/arch/arm/mach-sunxi/fel.c:139-156`.
* **Mechanism (adversarial trace):** cold NAND boot → SPL sets GP3 (`0x0709010c` = `0x43504635`), arms the 6 s WDT and jumps to ROM FEL (`fel.c:147-156`). If no host connects, the WDT resets the chip; SPL runs again and must take the *consume* branch (`fel.c:141-146`: clear GP3, stop WDT, continue to DDR init and NAND boot). That branch is reachable **only if GP3 survives the WDT reset**.
* **Failure mode:** if the sun20i WDT reset clears (or the ROM re-initializes) GP3, the consume branch never runs; every SPL entry re-arms the window and re-jumps to ROM — an **infinite FEL-window loop in which the dongle never reaches NAND boot**. A power cycle does not help (a fresh boot simply opens a new window). The only exits are a host FEL session inside a 6 s window or `fel-catch-disarm.sh` catching the device.
* **Also note (retention is RTC-domain dependent):** the consume marker can also be consumed by a *power interruption* inside the window (`README.md:15`), after which the next boot proceeds directly to a normal NAND boot with **no** FEL window — if that NAND image is broken, recovery needs one more power cycle (next fresh boot re-opens a window). Recoverable, but deploy notes must state it.
* **Gate (before Phase 2B deploys/writes anything):** Phase-2 step 1/2 experiments (`probe-brom-and-wdt.sh`, `fel-catch-disarm.sh`, `README.md:34-35`) must confirm (a) GP3 survives the actual warm WDT reset, (b) fresh ROM entry leaves the WDT armed. If either fails, the pre-committed fallback (`README.md:36`: explicit-only GP2 handler, timed policy disabled) **must** be the build that is ever flashed. Do not write any timed-window SPL to NAND before this is settled.

### B2 — Stage-N1 PID 1 never services a watchdog; an armed boot WDT at Linux entry is a guaranteed reboot loop

* **Where:** `nand-image/nand_init.c` — the only watchdog code is *reporting* (`emit_watchdogs`, `nand_init.c:814-856`, using `O_PATH` presence probes `782-796` that deliberately do not open/start anything). There is **no** open/write of `/dev/watchdog` anywhere in PID 1. By contrast the FEL-window fallback plan itself demands the opposite discipline (`spl-fel-window/README.md:36`: "Keep servicing the boot WDT until that handoff").
* **Trigger chain on the NAND path:** the window build's SPL autostarts the DM watchdog on the normal-boot path ("probes the DT watchdog, stops stale hardware state and autostarts with the configured 16-second timeout", `spl-fel-window/README.md:21`); U-Boot proper does not stop it before `bootm` (the reference boot command in `nand-image/ARCHITECTURE.md:62-71` contains no `wdt stop`); the pinned kernel has boot-watchdog handling enabled (`ARCHITECTURE.md:85-86`), which *preserves* an already-running watchdog for userspace to take over — and nothing ever does.
* **Consequence:** 16 s after Linux entry, hardware reset → repeat → **autonomous reboot loop** on the NAND chain. The 12.1 h live soak (`WIFI-BT-FIX-EVIDENCE.md:49`) only proves the *RAM-preview* chain leaves the WDT disarmed; it says nothing about the NAND chain.
* **Fix (either, verified before first autonomous NAND boot):**
  1. U-Boot proper boot command executes `wdt stop` before `bootm`, **and** Phase-2 confirms WDT state at Linux entry via the existing `WDT` COM4 command (`nand_init.c:814-856` already reports `bootstatus`/`state`), **or**
  2. PID 1 opens `/dev/watchdog` and pings it until the intended OS takes over (matching the fallback plan's own wording), with `magicclose`/handoff handled on `REBOOT_FEL`.

### B3 — SPL loader geometry (4096-byte pages, FIRST_BLOCK=4/BLOCK_COUNT=12) does not match the live-observed F35SQA001G (2048+64, 64 pages/block, 128 KiB blocks)

* **Where:** `nand-image/ARCHITECTURE.md:34-40` ("The pinned SPL configuration uses 4,096-byte pages and 64 pages per block. Its FIRST_BLOCK=4 and BLOCK_COUNT=12 therefore cover the 1–4 MiB U-Boot partition … The actual NAND ID, page and erase geometry, ECC and BootROM SPL replication still require board validation"); `README.md:3` ("The inherited NAND geometry, FIT placement, and stock NAND compatibility still need qualification"); chip side: FORESEE `F35SQA001G` = `cd 71 71`, 2048+64, 64 pages/block, 1024 blocks of 128 KiB (Linux `foresee.c` `NAND_MEMORG(1, 2048, 64, 64, 1024, 20, 1, 1, 1)`), consistent with the live-observed `full_page` Boot0 stride noted in the brief.
* **Consequence:** a flashed SPL whose read window/stride assumes 4 KiB pages cannot correctly load its own firmware FIT from a 2048+64 part → non-booting image (not a hard brick — recoverable via FEL window/BROM — but it burns the first autonomous boot attempt and can strand the dongle in the FEL loop of B1 if that is unresolved too).
* **Gate:** Phase 2B must reconcile the SPL loader geometry (page size, spare handling, BROM boot0 replication, the 1–4 MiB window) against the live-confirmed F35SQA001G geometry **before any write/flash step**. The read-only Phase 2A raw dump is unaffected and is in fact the instrument that proves the geometry.

---

## 2. WARNINGS

### W1 — Post-capture ECC classification is optional and silently skipped without a profile

`fel_spinand_raw_reader.py:777-866` (`verify_dump_passes`): only the OIP bit is unconditionally checked (`830-831`); `ecc_class` is computed **only when a profile is supplied** (`842-843`, CLI `--jedec-id`, `887-888`). Without `--jedec-id cd7171`, pages with `0xC0=0x20/0x30` (uncorrectable on this part, see §4/V5) pass into the manifest unclassified. **Operator rule: always verify captures with `--jedec-id cd7171`** (the C dumper's per-page status sidecar makes this possible: `v851se_spinand_ro_dump.c:410`).

### W2 — `verify_boot0_raw_layout.py` never gates Boot0 "validity" on ECC class, and the eGON checksum is weak

`verify_boot0_raw_layout.py:104-107` computes `valid` from `checksum_pass && markers present && !bad_block` only; `ecc_summary` (`114-130`) is informational. The eGON checksum is an additive word sum with the header word excluded plus a stamp (`19-22`) — additive sums can cancel bit flips, so an uncorrectable-ECC page could in principle still validate. **Before trusting `valid_copies` for any flash decision, require the manifest's `ecc_class` to be `clean`/`corrected` for every page of the copy** (or harden the script to do so). Related: the C dumper itself never enforces the class — `v851se_spinand_ro_dump.c:16-24` polls OIP only and writes the page bytes regardless of 0x20/0x30; correct for imaging, but the status sidecar must be checked afterwards (W1).

### W3 — `--plane-bit 12` must never be passed for F35SQA001G

FORESEE F35SQA001G is **single-plane** (Linux `foresee.c` `NAND_MEMORG(…, planes_per_lun=1, …)`; corroborated by Rockchip data). The C dumper accepts `--plane-bit 12` (`v851se_spinand_ro_dump.c:242-244`) and would then offset odd-block cache-read columns by `0x1000` — wrong (or at best undocumented don't-care) for this part. The default (no plane bit → column = raw offset) is correct; the Python reader is inherently safe here (`fel_spinand_raw_reader.py:620-621` only sets a plane when `planes_per_die == 2`, which the F35SQA001G profile never does). Keep the flag for genuine dual-plane parts only, and note it in the capture runbook.

### W4 — GCR is not saved/restored; TCR/PC_CFG0/SPI0_CLK/SPI_BGR are

`v851se_spi0_ro.h:107-127` saves `PC_CFG0`, `SPI0_CLK`, `SPI_BGR` before touching anything and `129-142` restores them (and de-gates the controller if it was previously off), but GCR is left in `MASTER_ENABLE|GCR_TP` state on the success path. Benign in both target contexts (live kernel has SPI0 gated off, `WIFI-BT-FIX-EVIDENCE.md:53`; FEL pre-boot context has no other SPI0 consumer), but if this code is ever reused alongside an active SPI0 consumer, save/restore GCR as well.

### W5 — `SH` child time budget is data-volume-elastic; a continuous producer can stall COM4 well beyond the nominal 30 s

`nand_init.c:1296-1331`: `elapsed_ms` advances 20 ms per EAGAIN poll but only **1 ms per 64 successful reads**; with a child that keeps the pipe full (e.g. `SH while :; do echo x; done`), the 30000 ms budget corresponds to ~1.92 M reads (hundreds of MB) before the SIGKILL at `1333-1364`. During this window PID 1 services nothing else (no heartbeat, no `REBOOT_FEL`, no reaping of other children). Bounded and trusted-channel-only, but worth a wall-clock (CLOCK_MONOTONIC) deadline if `SH` is ever exposed beyond the diagnostic host.

### W6 — FEL-downloading the *NAND* SPL image would still open a timed window

The hook gate checks the eGON header's ROM boot-media stamp (`uboot-src/arch/arm/mach-sunxi/board.c:553-555`, `sunxi_egon_valid` `271-274`, `boot_media` at header offset 0x28 per `include/sunxi_image.h:35-77`), not how the SPL got into SRAM. FEL-loading the same image (stamped `SUNXI_BOOTED_FROM_SPI_NAND`) therefore also sets GP3/arms the WDT — an operational surprise during bench testing, not a safety bug (the window simply expires and resets). Avoid FEL-loading the window image when a clean host session is wanted.

### W7 — UBI attach leaves fastmap enabled; a stale on-flash fastmap can be rewritten during "diagnostic" boot

`nand_init.c:998-1001` sets only `ubi_num/mtd_num/vid_hdr_offset` — `disable_fm` stays 0. This stays inside the documented "normal UBI/UBIFS recovery and writes within the UBI partition" policy (`ARCHITECTURE.md:95-96`), but if the stock partition carries a stale fastmap, attach may rewrite it inside the UBI partition even when the operator intends a purely observational boot. Cheap hardening: `.disable_fm = 1` in `struct ubi_attach_req` makes attach-time strictly read-only. (Blank NAND is unaffected — see V9.)

### W8 — BootROM dump custody is procedural, not enforced

`probe-brom-and-wdt.sh` is careful on creation: `umask 077` (`:4`), exactly-one-device check (`:26-30`), pinned ROM version (`:31-35`), private-HOME validation rejecting `/mnt/*`, project dirs and Git roots (`:37-44`), `mktemp -d` under that HOME (`:45`), exact 64 KiB size check (`:48-51`). But the private dump directory path is printed to stdout (`:46`, lands in session logs), the dump persists in `$HOME/.catplay-brom.*` until manually deleted, and "Keep the dump out of Git" (`README.md:34`) is a procedure, not a mechanism. Recommend: wipe the dump dir at script exit after analysis, and treat any transcript containing the path as sensitive-adjacent.

### W9 — DDR2 training watchdog gap (known, must be carried into deploy notes)

Between the GP3-consume WDT stop (`fel.c:142-144` in `uboot-src`, `v851s_fel_wdt_stop` `121-124`) and the DM watchdog autostart in `board_init_r`, DRAM init runs unwatched (`spl-fel-window/README.md:21` admits "DRAM training precedes that initialization and has a watchdog coverage gap"). A training hang needs a power cycle to recover (a fresh boot then re-opens a window because GP3 was consumed before the hang). Acceptable for Phase 2; must be stated in the deployment risk notes, and is *not* covered by the ROM FEL window.

### W10 — `handle_sh_command` inherits the gadget environment and grants root shell over COM4 by design

`nand_init.c:1216-1384` runs `/bin/busybox sh -c <cmd>` as root; `l3b-start.sh:62-75` binds the TCP staging receiver to the NCM address with a size cap (`ulimit -f` 4 MiB) and a pinned SHA-256 gate before `tar -xzf` to `/` (`:64-67`). Both are point-to-point over the dongle's own USB link and hash-gated, and the archive hash is the trust anchor (no archive is stored in the repo, `ARCHITECTURE.md:115-119`). No action required for Phase 2; keep COM4/NCM physically private and re-pin the hash per stage archive.

---

## 3. VERIFIED SAFE

**S1. Zero write/erase/mutating opcodes — enforced at three independent layers.**
Allowlist is exactly `{0x9f RDID, 0x0f GET_FEATURE, 0x13 PAGE READ, 0x03 READ CACHE}` (`v851se_spi0_ro.h:40-43`; `fel_spinand_raw_reader.py:36-46`). No `0x1f` (SET FEATURE), `0xff`, `0x02/0x32/0x84/0x34` (program), `0xd8` (erase), `0x06` (WREN), `0x10` (program execute), `0xab`, `0xb9` appears in any tool source (grep over `spinand-reader/*.{c,h,py,sh}`; the only `0x1f` in the tree is the *bench* code's feature restore in `uboot-src/arch/arm/mach-sunxi/spl_spi_sunxi.c:809`, which is not part of the audit tools and is excluded by Kconfig, see S9). Layer 1: C gate at the MMIO boundary with `noipa` so constant-folding can't bypass it (`v851se_spi0_ro.h:144-159`); the SRAM probe is further restricted to RDID/GET_FEATURE only (`v851se_spi0_ro.h:151-156` under `SRAM_PROBE`). Layer 2: Python transport hard allowlist that no policy object can widen (`fel_spinand_raw_reader.py:310-342`, `test_policy_cannot_expand_allowlist` proves it). Layer 3: tests assert rejection of the full forbidden set `0xFF,0x1F,0x06,0x04,0x02,0x84,0x10,0xD8,0x05,0xAB,0x0B,0x32` (`test_fel_spinand_raw_reader.py:45-60,318-326`).

**S2. F35SQA001G command framing is correct.** RDID is an opcode+dummy part (Linux `SPINAND_READID_METHOD_OPCODE_DUMMY`); the probe reads both no-dummy and dummy-0 forms and classifies (`fel_spinand_raw_reader.py:559-578`; C probe reports both, `v851se_spi0_ro.h:205-214`). `0x03` cache read is forced into the exact 4-byte form (opcode, 16-bit column, zero dummy byte) this part requires (`v851se_spi0_ro.h:157-159`, `fel_spinand_raw_reader.py:341-342`).

**S3. F35SQA001G ECC decode matches upstream Linux exactly.** `ECC_PROFILE_2BIT`: clean=`0b00`, corrected=`0b01` (0x10), uncorrectable=`{0b10,0b11}` = **both 0x20 and 0x30** (`fel_spinand_raw_reader.py:226-227`), resolved automatically from manufacturer `0xCD` (`:233-243`). Upstream `f35sqa002g_ecc_get_status` (assigned to F35SQA001G in Linux `foresee.c`) treats `STATUS_ECC_NO_BITFLIPS`=0x00 clean, `STATUS_ECC_HAS_BITFLIPS`=0x10 corrected, and *everything else* — including 0x20 and 0x30 — as `-EBADMSG`. The repo's decode is therefore equivalent-or-stricter, and "unknown" is unreachable for a 2-bit field. Uncorrectable pages abort the offline dump path (`read_raw_page` raise, `fel_spinand_raw_reader.py:633-638`; `test_uncorrectable_aborts_dump`). See W1/W2 for the two places where enforcement is *optional*.

**S4. MMIO save/restore and signal safety.** `spi0_init` snapshots `PC_CFG0/SPI0_CLK/SPI_BGR` before any write and applies a known-safe pinmux (`v851se_spi0_ro.h:109-124`); restore runs on every path: normal (`v851se_spinand_ro_dump.c:415-419`), init failure (`:391-395` — "caller must restore even if controller reset times out", header `:106`), and signal handler (`on_signal`, `:91-101`) which quiesces an in-flight exchange (`wait_clear TCR,XCH`), restores, then exits. Ownership of `active_bus` is transferred only while signals are blocked (`:380-390`, `:415-420`); the big `page_buffer` is static, not stack (`:88`). `/dev/mem` is opened `O_RDWR|O_SYNC` solely for three 4 KiB maps that are unmapped at exit (`:355-364`, `:427-429`). The status sidecar is created `O_EXCL` 0600 (`:374`) — refuses to clobber.

**S5. No FEL SRAM 0x28000/0x28800 collision — enforced at build, upload and run time.** Linker ASSERTs: entry at 0x28000, text strictly below 0x28800, zero writable globals (`fel_spinand_probe_sram.ld:4-9`); the uploader checks payload ≤ 0x800 and 4-byte alignment, then writes payload + zeroed result area in one upload and **readbacks before exec** so stale code can never run (`fel_spinand_probe_xfel.py:41-57`); after exec the 32-byte result is re-read and must match the wire struct and magic `SNP1` (`:19-24`, `_Static_assert(sizeof(struct probe_result)==32)` `v851se_spi0_ro.h:64`). The probe restores the bus before publishing (`fel_spinand_probe_sram.c:18`) and its `_start` preserves SP/LR (`:36-37`).

**S6. sun20i WDT usage in 0038 and the SRAM probe is register-exact vs. the in-tree driver.** CTRL `+0x10` reload `0x14af` = `WDT_CTRL_RELOAD` (`sunxi_wdt.c:20`); CFG `+0x14` reset-mode `&~0x3 | key | 1` = `wdt_reset_mask/val/key` (`:96-101`, `sun20i_wdt_reg:171-179`); MODE `+0x18` shift-4 interval + enable + key (`:104-109`); stop = key-only write to MODE (`sunxi_wdt_stop`, `:114-123`) — identical to `v851s_fel_wdt_stop` (`fel.c:121-124`). Timeout encoding: `wdt_timeout_map[6]=0x6` = exactly 6 s (`sunxi_wdt.c:42-60`), so `CONFIG_SUNXI_FEL_BOOT_WINDOW_TIMEOUT=6` → 6 s window; `sunxi_fel_recover()`'s interval 0 = shortest reset (`fel.c:169`), consistent with the driver's `[0]=0x0`. The probe assembly writes the same triple with `dsb/dmb` barriers (`wdt-fel-probe.S:30-51`), and `fel-catch-disarm.sh:14` disarms with the same stop word (`0x16aa0000` to `0x020500b8`) then verifies enable-bit clear, same-device identity and ROM version after 8 s (`:34-53`). The objdump in `offline-audit.log` confirms the built SPL actually writes these constants (CFG/MODE/CTRL at `0x2511c/0x2513e/0x2514a`, WDT stop at `0x24fa8`, GP2/GP3 accesses with readback barriers at `0x25042-0x25056`/`0x250e0-0x250f4`).

**S7. GP3 has exactly one owner in the window build.** The only other writer of `0x0709010c` in the whole U-Boot tree is the SPI-NAND benchmark (`uboot-src/arch/arm/mach-sunxi/spl_spi_sunxi.c:797` under `CONFIG_SPL_SUNXI_SPI_NAND_BENCH_RTC`), which the window Kconfig explicitly excludes (`depends on !SPL_SUNXI_SPI_NAND_BENCH_RTC`, `0038:28`). Forced boot-device variants are likewise excluded (`0038:27`).

**S8. The window hook only fires for a ROM-loaded SPI-NAND eGON image.** Gate: valid `eGON.BT0` magic (`sunxi_egon_valid`, `board.c:271-274`) **and** ROM boot-media stamp `SUNXI_BOOTED_FROM_SPI_NAND` at header offset 0x28 (`board.c:553-555`; `sunxi_image.h:35-77`). Explicit GP2 requests bypass the timeout and always yield an untimed session with the WDT stopped (`fel.c:139-140,154-156`); every RTC write is readback-verified with up to 1000 retries (`fel.c:11-29`), and any clear/set failure degrades to the safe untimed path (`fel.c:140,146,150`).

**S9. Blank NAND cannot be mutated by Stage-N1 UBI attach.** `attach_ubi` refuses to run unless a *pre-existing* UBI erase-counter header (magic `0x55424923`, CRC-checked, `nand_init.c:923-963`) **plus** a CRC-valid layout-volume header (magic `0x55424921`, volume id `0x7fffefff`) are found by scanning **the read-only `mtd…ro` node** (`:983-994`, comment at `:942-944`); `find_ubi_mtd` fails closed on duplicate matches, name/offset/size mismatches (`:898-915`, `:973-975`), and the attach is restricted to the uniquely named `ubi` partition at offset `0x02500000` size `0x05b00000` (`:903-910`). Blank/unknown flash ⇒ `vid_offset==0` ⇒ `-1` ⇒ no attach, no format, no writes.

**S10. `secure_storage` is read-only in the kernel path, and the map is verified in the built artifacts.** Partition table (`verify_nand_layout.py:35-39`) marks `boot0`, `uboot`, `secure_storage` read-only; the generator emits `read-only;` for exactly those (`generate_stage_n1_dtbs.py:19-23`); the verifier enforces the exact expected map including RO flags (`verify_dtb`, `verify_nand_layout.py:100-141`, RO check at `:136-139`); the built DTB carries them (`out/board-nand-mtd.decompiled.dts:652-656` and `out/verification.txt` PASS lines). Boundary alignment is checked at 128 KiB erase blocks (`check_nand`, `:87-93`). (Residual trust boundary outside this repo's scope: any *U-Boot-side* or raw-FEL writer can ignore kernel RO flags — Phase-3 flash tooling must honor the same map; ARCHITECTURE.md:54-60 already requires the same fixed layout in proper's control DT.)

**S11. PID 1 COM4 loop is hang- and crash-resistant.** No signal handlers exist to crash (PID 1 ignores default-fatal dispositions); the tty is `O_NONBLOCK` with close/reopen reattach (`nand_init.c:1443-1458`, loop `1512-1524`); write failures latch `tx_failed` and force a clean reattach (`:1512-1517`, `write_all` `:384-401`); children are reaped every 50 ms tick (`:287-294`, `reap_children`); SH children are SIGKILLed and reaped even on the fallback path (`:1333-1364`); `REBOOT_FEL` acknowledges, syncs, then `LINUX_REBOOT_CMD_RESTART2` with `"usb"` (mode-usb reboot-mode → GP2 `0x5aa5a55a`) and falls back to plain `RESTART` if the first syscall fails (`:1550-1563`; reboot magics verified at `:55-58`). Gadget setup has a CDC-ACM-only fail-safe fallback that unbinds NCM cleanly (`:645-658`, `:763-778`). Watchdog *presence* probing uses `O_PATH` and cannot start a WDT (`:782-796`).

**S12. Host-side Phase-2 scripts fail closed.** `probe-brom-and-wdt.sh`: umask 077 (`:4`); requires exactly one FEL device (`:26-30`) and the pinned ROM version (`:31-35`); every `xfel` call is time-boxed; BROM dump goes to a 0700 mktemp dir under a validated private HOME (`:37-51`, see W8); passive USB observation with the explicit caveat that a USB transition alone cannot prove a WDT reset (`:79-87`). `fel-catch-disarm.sh`: single-device enforcement (`:10-13`), disarm loop (`:8-19`), post-disarm enable-bit check (`:34-41`), 8 s hold with same-USB-address and version re-check (`:43-53`). `build-offline.sh` verifies the enabled config settings explicitly before building (`:24-29`) and produces hash-pinned artifacts (`:52-57`).

**S13. Offline build evidence is internally consistent.** `offline-audit.log`: forward+reverse patch apply OK; `bash -n` on all three scripts; all four SHA256SUMS entries OK; eGON declared length 0xe000 with checksum 0xe61fec47 verified; padded image 57,344 B ≤ `CONFIG_SPL_MAX_SIZE=0x1dfa0` with 65,440 B margin; disassembly present for all paths (S6). `out/SHA256SUMS` files exist for both `spl-fel-window/out/` and `spinand-reader/out/` and were read back matching. `nand-image/out/verification.txt` records PASS for the fixed-partition/DTB checks and the 64 MiB DRAM overlap model, consistent with `verify_nand_layout.py`/`verify_proper_handoff.py` logic (native host re-execution of the real U-Boot `boot_ramdisk_high`/`boot_relocate_fdt`/`fdt_initrd`/LMB code, `verify_proper_handoff.py:129-209`).

---

## 4. F35SQA001G-specific audit result (task item 2, explicitly)

| Check required by the brief | Result |
| --- | --- |
| ID `0xCD 0x71 0x71` handling | Correct: mfr `0xCD` → 2-bit ECC profile (`fel_spinand_raw_reader.py:233-243`); RDID opcode+dummy classification handles it (`:559-578`) |
| 2048+64 page/OOB | `MAX_PAGE_BYTES = 16384+1024` bounds the static buffer (`v851se_spinand_ro_dump.c:4,88`); `parse_dump` caps page ≤16384, spare ≤1024 (`:237-241`); geometry validated ≤ 24-bit rows and plane-bit rule (`fel_spinand_raw_reader.py:114-138`) |
| 2-bit ECC status `[5:4]` | S3: repo decode ≡ upstream `f35sqa002g_ecc_get_status` |
| **`0x20` vs `0x30` uncorrectable handled everywhere?** | **Yes in the offline mock path** (raise, `fel_spinand_raw_reader.py:633-638`) **and in profile-based verification** (`:842-843`). **Two gaps:** the C dumper writes such pages to stdout with the status byte in the sidecar but does not itself fail (W2), and `verify_dump_passes`/`verify_boot0_raw_layout` only classify when a profile is supplied / never gate validity on class (W1/W2). With `--jedec-id cd7171` + a manifest grep for `"uncorrectable"`, the exposure is closed operationally |
| `full_page` Boot0 stride (live-observed) | Supported: `verify_boot0_raw_layout.py:101-107` tests both `brom_1024_per_page` (classic 1 KiB-per-page BROM stride) and `full_page` (whole 2048 B) per block, checksum-stamped, with factory-BBM marking on pages 0/1 (`:96-97`) |
| Zero write/erase/`0xff`/`0x1f` opcodes | S1: verified by grep + tests, three enforcement layers |
| MMIO save/restore | S4 (with the minor W4 GCR note) |
| No 0x28000/0x28800 BootROM FEL SRAM collision | S5: link-time ASSERT + upload pre-clear/readback + result magic; payload 140/156 B ≪ 0x800 limit; the FEL command-handler's own stack/state is outside the touched range in the default return variant (`wdt-fel-probe.S:61` preserves SP/LR/r4-r11; only r0-r3 used) |
| Plane handling vs. single-plane part | Safe by default; `--plane-bit 12` must not be used (W3) |

---

## 5. Bonus BT UART2 finding — verification against source (task item 4)

### 5.1 Claim-by-claim verification of `WIFI-BT-FIX-EVIDENCE.md` §2.2

| Evidence claim | Verdict | Proof |
| --- | --- | --- |
| 1. "`2500800.serial: ttyS0` … kernel serial console attached to UART2 while `aic,aic-bt` is bound beneath it" | **Partially correct — corrected:** UART2 *is* `ttyS0` and *is* simultaneously the parent of the `aic,aic-bt` serdev, but the pinned DT attaches **no console** to it: `/chosen` contains only `bootargs = "rdinit=/init"` — no `stdout-path`, no `console=` (`board-ram-only-l3b.dts:9-11`). The quoted dmesg line is serial-core port registration, not console attach. The -110 failure needs no console sharing to occur; however, if any future boot chain adds `console=ttyS0`, it *would* corrupt the HCI stream on the shared port. Keep consoles off UART2 (the Stage-N1 diagnostics already use USB ACM `/dev/ttyGS0`, `nand_init.c:1443-1458`) |
| 2. "HCI Reset times out: `hci0: Opcode 0x0c03 failed: -110`" | **Consistent with the verified mechanism** (below): host HCI UART at 115,200 vs chip BT UART at 1,500,000 ⇒ every HCI command times out (ETIMEDOUT = -110). The 0014 patch header also documents the second timeout source: loading `hci_uart` before `aic8800_bsp` patches the chip makes the kernel "silently remove the device forever" after a Reset timeout (`0014-bluetooth-….patch:5-11`) — the Stage-N1 module order (`WIFI-BT-FIX-EVIDENCE.md:12`, `aic8800_bsp → aic8800_fdrv → crc_ccitt → btrtl → hci_uart → aic8800_btlpm`) already satisfies the required order; keep it |
| 3. "`max-speed = <0x1c200>` (115,200) vs driver default 1,500,000 unless `c2a,uart_baud` on `mmc@4021000`" | **Confirmed in source.** DT: `bluetooth { compatible = "aic,aic-bt"; max-speed = <0x1c200>; uart-has-rtscts; }` under `serial@2500800` (`board-ram-only-l3b.dts:337-341`), and `mmc@4021000` carries **no** `c2a,uart_baud` (`:576-603`). Kernel: `hci_aic.c` defaults `speed = 1500000` then overrides from DT `max-speed`/`speed` and calls `hci_uart_set_speeds(hu, speed, speed)` (`0014` patch lines 204, 225-228). Vendor driver: chip-side BT UART baud comes from `aicbt_info[].uart_baud` = `AICBT_UART_BAUD_1_5M` (1500000) default (`aic_bsp_driver.h:464-469,522`), overridable only by `c2a,uart_baud` on the SDIO *host* node (`aic_bsp_driver.c:1704-1710` comment "SDIO functions have no OF child on this platform; use the host node", `:1737-1742`), and is injected into the chip's BT patch table at `:1757`. For AIC8800D80 `btenable=1` and `aicbt_init()` runs before `aicwifi_init()` (`:2247-2265`, `:2310-2319`) — matching the evidence doc's sequencing claim (its exact line numbers 2147/2205-2212 refer to a different copy of the file; the build copy used here is cited instead) |
| 4. "Move console off UART2 and align `max-speed`/`c2a,uart_baud`" | **Adopted with the correction of claim 1.** The DT needs no console change; alignment is delivered by `bt-uart2-fix.patch.proposed` |

### 5.2 The failure mechanism, end to end (verified)

Chip side at 1.5 Mbd: `aic8800_bsp` → `aicbt_init()` (`aic_bsp_driver.c:1792-1816`) → patch table `*(data+11) = uart_baud = 1500000` (`:1757`). Host side at 115 kbd: `hci_uart` serdev binds `aic,aic-bt` and applies `max-speed = <0x1c200>` (`0014` patch 225-228). Every HCI command byte framed at 115,200 is noise at 1,500,000 ⇒ no response ⇒ `hci0: Opcode 0x0c03 failed: -110`. Flow control is already consistent (parent + child `uart-has-rtscts`; `aic_setup` enables it, `0014` patch 126-137, 219-221; chip default `AICBT_UART_FLOWCTRL_ENABLE`), so the baud is the sole mismatch.

### 5.3 The proposed fix (`audit/bt-uart2-fix.patch.proposed`)

Aligns **both** sides at the AIC vendor default 1,500,000 (`0x16e360`), which is also the Linux `hci_aic.c` in-driver default:

* `serial@2500800/bluetooth`: `max-speed` 115200 → **1500000** (host HCI UART).
* `mmc@4021000`: adds explicit **`c2a,uart_baud = <0x16e360>`** so the chip-side patch table no longer depends on the compiled `AICBT_UART_BAUD_1_5M` default (defense against a future driver-default change).

Deliberately **not** done, with reasons in the patch header: no console changes (none needed per 5.1), no `speed` property added (`max-speed` is sufficient; `speed` would merely override it), no flow-control changes (already consistent), no `stdout-path` added (would *create* the console conflict), and the patch is explicitly **post-bringup only** — Wi-Fi/AP and Stage-N1 NAND bring-up do not depend on it.

### 5.4 Patch validation (performed in this audit, artifacts under `audit/validation/`)

1. **Applies cleanly:** `git apply --check` and `git apply` on a fresh copy of `board-ram-only-l3b.dts`; result byte-identical to the reference modified copy (`cmp` clean).
2. **DTS syntax:** compiled with dtc 1.7.2 (the kernel's `scripts/dtc` binary, executed read-only — see §6). Base and patched DTS each compile with the **same 140 pre-existing warnings** of the decompiled-DTS class (raw-number phandle references), **zero errors**, and the normalized warning sets are identical — i.e. the patch introduces **no new diagnostics**.
3. **Semantic diff of the compiled DTBs:** decompile-and-diff shows exactly the two intended changes and nothing else:
   `serial@2500800/bluetooth: max-speed = <0x16e360>` (was `<0x1c200>`) and `mmc@4021000: c2a,uart_baud = <0x16e360>` (new).

---

## 6. Scope compliance disclosure

* **Read (allowed set):** everything under `/data/workspace/catplay-nand-bringup/{spl-fel-window,spinand-reader,nand-image,WIFI-BT-FIX-EVIDENCE.md}` (sources, tests, `out/SHA256SUMS`, `out/verification.txt`, decompiled DTBs, `offline-audit.log`, and the patched tree `spl-fel-window/uboot-src/`); `aic_bsp_driver.c` / `aic_bsp_driver.h` from the allowed integration tree's public yocto work directory (`issue87-yocto/.../aic8800-git/src/SDIO/driver_fw/driver/aic8800/…`); `0014-bluetooth-add-basic-HCI-driver-for-AIC8800.patch` from `/data/workspace/v851se-integration-20261121-reviewed/meta-carlinkit-mini/recipes-letux/linux-letux/files/`. The brief named `board-ram-only-l3b.dts` for verification; its only copy resides at `/data/workspace/catplay-diag-boot.Lxl8Ip/out/board-ram-only-l3b.dts`, which is the pinned base of the in-scope `nand-image` build (`verify_nand_layout.py:21-31` pins its DTB hash) and whose byte-identical DT content is also present in-scope as `nand-image/out/board-ram-preview.decompiled.dts`; both were cross-checked and agree. Public web datasheet facts for F35SQA001G (upstream Linux `foresee.c` encode of the Longsys datasheet) were fetched read-only for ECC/geometry semantics.
* **Executed (no hardware, no orch):** `grep/sed/diff/git apply/cmp/python3` text processing; the kernel `scripts/dtc` binary **executed only** (no file under any `v851se-*` tree was modified, created or deleted — all outputs live in `/data/workspace/catplay-nand-bringup/audit/`).
* **Not done:** no live USB/FEL/jLap/hardware commands, no `orch` interaction, no reads of private backups, NAND dumps, keys, or any `issue*-private` file contents beyond executing the already-built dtc binary.
* **Written:** `PHASE1-2-AUDIT-REPORT.md`, `bt-uart2-fix.patch.proposed`, and the validation evidence under `audit/validation/` — all inside the audit directory only.

---

## 7. Required operator actions, condensed

1. **Before Phase 2B writes/deploys anything:** close B1 by live-confirming GP3 retention through a warm WDT reset and WDT behavior under fresh ROM entry (`probe-brom-and-wdt.sh`, `fel-catch-disarm.sh`); otherwise fall back to the pre-committed explicit-only GP2 build.
2. **Before the first autonomous NAND boot:** close B2 (`wdt stop` in the proper boot command or a PID-1 watchdog custodian, verified via the `WDT` COM4 report).
3. **Before any flash/write step:** close B3 by qualifying the SPL loader geometry against the live-confirmed 2048+64 F35SQA001G.
4. **On every capture:** verify with `--jedec-id cd7171` and grep the manifest for `"uncorrectable"` (W1/W2); never pass `--plane-bit 12` for this chip (W3).
5. **Post-bringup only:** apply `bt-uart2-fix.patch.proposed` for full Bluetooth HCI (§5).
