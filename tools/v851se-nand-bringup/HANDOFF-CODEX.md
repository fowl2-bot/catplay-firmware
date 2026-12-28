# Codex Handoff — Carlinkit Mini SE (V851SE / `F35SQA001G`) Standalone NAND Bringup

Generated: 2026-11-26T14:28+11:00 (AEDT)  
Workspace: `/data/workspace/catplay-nand-bringup/`

---

## 1. Purpose & Approval Status

- **Goal:** Make the physically sealed Carlinkit Mini SE (Allwinner V851SE / `sun8iw21p1`, 64 MiB DDR2, soldered 128 MiB FORESEE `F35SQA001G` SPI-NAND, no SD slot) recoverable over USB (`5s-FEL` or explicit `GP2` SPL window + U-Boot proper fallback) and booted standalone from NAND with `COM4` serial diagnostics, USB-NCM (`10.42.0.2`), and Wi-Fi/BT/CatPlay.
- **Explicit user approvals active:**
  - Updated plan approved **including gated hardware writes** (`"ok, keep going with what you can. updated plan approved, including hardware writes!"`).
  - Periodic **non-blocking** check-ins requested with `orch` coordinator (`meta-orchestrator.queue-coordinator`, do not involve subagents in `orch`):
    - `[Orch coordinator — ChatGPT handoff (25 Nov 2026)](t3-thread://v2/d1d6300a-6b4c-4426-b7bf-89eea62dd7a4/mcp:launch:eebe62b0ede968cc459eb2bab1f2fd1b9b5887c182d419ce17ae96e031e5e0f0)`
    - Thread ID: `mcp:launch:eebe62b0ede968cc459eb2bab1f2fd1b9b5887c182d419ce17ae96e031e5e0f0`
  - User has ample `opencode-go/glm-5.3` credit (up to ~5 concurrent subagents productive when needed).

---

## 2. Hard Safety Invariants & Constraints

1. **Enclosure stays closed.** Never modify any `/data/workspace/v851se-*` worktrees — all new code, patches, and builds live strictly under `/data/workspace/catplay-nand-bringup/`.
2. **NEVER delegate to Astra or Opus** (including fallbacks).
3. **NEVER erase, write, or touch `secure_storage`** (`0x00400000..0x00500000`, `mtd2`, blocks `32..39`).
4. **NEVER run `xfel spinand *` or raw SPI opcodes `0xff` / `0x1f`.** Read-only SPI allowlist is `{0x9f, 0x0f, 0x13, 0x03}` only.
5. **NEVER commit, print, or pass private secrets/dumps** (`brom.bin`, full stock dumps, AP passphrases, MFi certs, Tailcat keys) into Git or subagent prompts.
6. **NEVER execute NAND writes** until Phase 2B WDT/GP3 proof, Phase 2C RAM preview, `target-mtd-tool` audit, and pre-`boot0` chain verification pass. Flash `boot0` LAST.

---

## 3. Current Live Hardware & In-Flight State (as of 2026-11-26 14:28 AEDT)

- **Zero NAND writes have been performed.**
- **Live USB / FEL state on `jLap`:**
  - Device is in **FEL mode** (`busid=2-4`, `VID:PID = 1f3a:efe8`, `STATE=Attached` to WSL `Ubuntu-20.04`).
- **Phase 2B (`task-483`) result — immediate next issue to resolve:**
  - The `usbipd 5.3.0` / `wsl.exe` native stderr fix (`Invoke-NativeCapture` in `phase2b-wdt-fel.ps1` / `phase2c-ram-preview.ps1`) worked cleanly:
    - `PHASE2B_FEL_PRESENT ok=1 busid=2-4`
    - `PHASE2B_USBIP_ATTACHED ok=1`
    - `PHASE2B_REATTACH_WATCHER_STARTED ok=1`
    - `PHASE2B_XFEL_VERSION_OK ok=1` (`AWUSBFEX ID=0x00188600`)
  - `phase2-runners/phase2b-wsl.sh:204` (`timeout 30s xfel read 0x0 0x10000 "$dump_dir/brom.bin"`) failed with `usb bulk send error` (`PHASE2B_ABORT reason=brom_read_failed`), aborting **before** running the FEL SPI-NAND cross-probe, 6 s WDT-in-FEL reset trials (`DEFAULT` and `ENTRY_0X20`), `GP3` retention (`0x0709010c == 0x43504635`), and `fel-catch-disarm.sh` (`0x020500b8 = 0x16aa0000`).
  - **What to check first:**
    1. Check whether `xfel version` in WSL is still responsive on `1f3a:efe8`.
    2. Investigate why `xfel read 0x0 0x10000` failed over USB/IP (e.g., whether V851SE BROM at `0x0` is < 64 KiB such as 32 KiB / 48 KiB, read-restricted, or failing on large chunk transfers — test `xfel read32 0x0` or smaller read sizes in WSL).
    3. Update `phase2b-wsl.sh` (and `parse_phase2_results.py` / `test_phase2_runners.py` if needed) so BROM read size/handling does not block the load-bearing SPI-NAND + WDT-in-FEL + `GP3` retention + `fel-catch-disarm.sh` proof, re-run local unit tests (`unittest discover`), restage to `C:\ProgramData\CatPlay\phase2-ro\`, and run `phase2b-wdt-fel.ps1` to obtain a conclusive `phase2b-verdict.json` (`recommended_spl`: `"5sfel"` vs `"gp2only"`).
- **In-flight GLM-5.3 delegated child (`target-mtd-tool`):**
  - Task ID: `node:delegated-task:command%3Amcp%3Acf5754d3-a878-43e2-916c-90bfb68b946e%3Adelegate-task%3Afdaaa3d2-5538-4e7c-8816-44301366f66a` (child of this thread `7fdb2ba3-1d40-4f1b-a90c-4f40f7525401`).
  - **Do NOT call `task_status` before completion wakes this thread.**
  - As of 14:26 AEDT, `/data/workspace/catplay-nand-bringup/target-mtd-tool/v851se_mtd_ubi_tool.c` (`61,062` B) existed and `out/` was empty; its completion notification will wake this thread in Codex.

---

## 4. Proven Live Hardware Facts & Backups

### Phase 2A-1 (Live RO SPI-NAND Probe over USB-NCM)
- Dual `--probe` runs returned byte-identical JSON (`spi0`/`bus-spi0` restored to `enable=0`):
  - Chip: **FORESEE `F35SQA001G`** (`0xCD 0x71 0x71`)
  - `rdid_no_dummy="ffcd7171"`, `rdid_dummy0="cd7171cd"`
  - Features: `feat_a0=0x00`, `feat_b0=0x10`, `feat_c0=0x00`, `feat_d0=0x00`
  - Geometry: `2048` B main + `64` B spare (`2112` raw B/page), `64` pages/block (`128 KiB` PEB), `1024` blocks (`128 MiB` = `138,412,032` raw bytes), `1` plane, 2-bit ECC status `[5:4]` in `0xC0`.

### Phase 2A-2 (Live Dual-Pass Raw Main+OOB+ECC Backup)
- **`jLap` location:** `C:\ProgramData\CatPlay\private-backups\v851se-f35sqa001g-raw-20261126\{pass1,pass2}.{raw,meta}.bin`
- **Pass 1 (`240.733 s`) & Pass 2 (`234.213 s`) byte-identical:**
  - Raw images: `138,412,032` B, SHA-256 `add074a867be3a3e5ae19bcc6103fa287538673fedbf88505c4e2b97c69e2344`
  - `0xC0` sidecars: `65,536` B, SHA-256 `de2f256064a0af797747c2b9f3df0de4f489eac731c23ae9ca9cc31`
  - `C0_HIST={"0x00":65536}`, `OIP_SET_COUNT=0`, `FACTORY_BAD_BLOCK_COUNT=0` across all 1,024 blocks.
- **DawnHA private mirror (`chmod 700`/`600`):** `/data/home/.catplay-private-backups/v851se-f35sqa001g-raw-20261126/{blocks0_7.raw.bin,pass1.meta.bin}`
- **Empirical Boot0 layout proof (verified against `blocks0_7.raw.bin`, `1,081,344` B, SHA-256 `fdde889ef5e229db3866a9e91e8df7c8020dcfde017bc7408accf2eb2482d867`):**
  - `spinand-reader/verify_boot0_raw_layout.py` confirmed **8/8 valid copies** (`blocks 0..7`, `45,056` B, SHA-256 `c11bc098a26c852c26a538978a4f8fd682d343c869db5aeaf8526e5366969e9e`) using **`full_page` (`2048` B/page)** stride (`brom_1024_per_page` fails checksum).
  - Direct OOB inspection of `blocks0_7.raw.bin` pages `0,1,2,21,22,23,63,64,65` found `oob_non_ff_count=0` (all 64 OOB bytes `0xFF`, standard internal ECC with no vendor BootROM OOB tags).

---

## 5. Verified Artifacts & Checksums (`/data/workspace/catplay-nand-bringup/`)

- **`f35sqa001g-boot/out/`** (`41/41` tests OK, `sha256sum -c SHA256SUMS` OK; includes `fixed-partitions`, partition `label`s, 24 MHz SPI clock, and `wdt dev watchdog@20500a0; wdt stop; mw.l 0x020500b8 0x16aa0000` in `CONFIG_BOOTCOMMAND` closing Audit Blockers B2 & B3):
  - `c128594319bcff8a0652d4ebc9fe6243b08a462b68df731991a7512d10152f58` `sunxi-spl-f35sqa001g-5sfel.bin`
  - `83b61760404f7a086919182d6797f2f0de76a54ea1f0c5e79f96690e2ee9e906` `sunxi-spl-f35sqa001g-5sfel.elf`
  - `daab83f93c6480b59271eb4b8ccb4d7611c03a82320890d5559a5e2d1c23ebda` `sunxi-spl-f35sqa001g-gp2only.bin`
  - `a8fb24c02c0501b9c722a8862f17cfce5b25f6638c13572b18089d70be06bead` `sunxi-spl-f35sqa001g-gp2only.elf`
  - `15bcdab19f84b869b27ebb604d955e2a5e28c1e3be98c152854810ae1bdc99fc` `u-boot-f35sqa001g.bin`
  - `214fe0ffd2ce3f8720a9c5dc5ade8dd0c47a09c57a6d9c5141e58e4f4317513c` `uboot-proper-fit.itb`
- **`nand-image/out/`** (`18/18` tests OK):
  - `4fa237fc82250c793231d8adadb0880e2e861f351f7fd03eb9d41669e6cff197` `stage-n1-ram-preview.fit` (`8,607,952` B; `spi0` disabled)
  - `1228f7a2c388365837317d8be9fedc827af8b64710eb35f84cdc16070d654b5a` `stage-n1-nand-mtd.fit` (`8,608,464` B; `boot0`/`uboot`/`secure_storage` `read-only;` in `board-nand-mtd.dtb`)
- **`spinand-reader/out/`** (`55/55` tests OK):
  - `8a3f71d572cad1dcc29e2f9114e95e7e42b6d7b9965caef7c03dbf43556049e9` `v851se_spinand_ro_dump` (`7,680` B)
  - `7d485acceeed69c918ec508a890f2542eb97383b5acda35c5f48f703d6e6d313` `fel_spinand_probe_sram.bin` (`992` B)
- **`spl-fel-window/out/`**:
  - `bec7abd722c6bef701857ad56f93839670ff506288b6d1cb39f3fb5c48ef697a` `sunxi-spl-wdt-fel-probe.bin`
  - `8d903b906c665dd23628ad7980005bafd722b94bece02c6ea9242578aae2822d` `sunxi-spl-wdt-fel-probe-entry-0x20.bin`
  - *Warning:* its `57,344` B `sunxi-spl.bin` uses 4K placeholder geometry — **DO NOT flash**.
- **`phase2-runners/`** (`32/32` tests OK; currently staged in `C:\ProgramData\CatPlay\phase2-ro\` on `jLap`):
  - `a83351b0ebbb2940cd791c4eba344ed70917841fc7aa37e7f68aed5cdf0de635` `phase2b-wdt-fel.ps1`
  - `f20a709bc4ae8c50260525cc9411243a7ca669d05bd8c84c7188fd6516c496e7` `phase2c-ram-preview.ps1`
- **`phase3-flasher/`** (`43/43` tests OK; 4-layer `secure_storage` write-block guard, defaults to `full_page` Boot0 stride)
- **`ubi-rootfs/`** (`53/53` tests OK; host has no `mkfs.ubifs`/`ubinize`, so target formats UBI via `target-mtd-tool`)
- **`audit/`**: `PHASE1-2-AUDIT-REPORT.md`, `bt-uart2-fix.patch.proposed` (post-bringup only; verified with `dtc 1.7.2`)
- **`WIFI-BT-FIX-EVIDENCE.md`**: AIC8800 6-module sequence & 12.1 h soak record
- **Pinned RAM helpers already on `jLap` (`C:\ProgramData\CatPlay\diag-bt-cf7f4958\`):**
  - `sunxi-spl.bin`: `7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d`
  - `u-boot.bin`: `c96ff38f2542a35c3a9a16244ddd79abd25c19501e7c841f5005bdce8e4907ec`
  - `catplay-diag-l3b-cf7f4958.fit`, `catplay-diag-wifi-761f7d01.tar.gz`, `runtime-283.tar.gz`

---

## 6. `jLap` / Windows / WSL / USB-NCM Operational Playbook

- **`jlap admin` account separation:** `/data/workspace/git-remotes/bin/jlap admin` runs as `NT AUTHORITY\SYSTEM`, which cannot invoke `wsl.exe` (`WSL_E_LOCAL_SYSTEM_NOT_SUPPORTED`). WSL `Ubuntu-20.04` belongs to interactive user `JLAP\fowlt`, so all WSL/`xfel` runs go through `Register-ScheduledTask -LogonType Interactive -RunLevel Highest` (pattern implemented in `phase2b-wdt-fel.ps1` / `phase2c-ram-preview.ps1`).
- **Command-line size:** Keep PowerShell `-EncodedCommand` `< 7,500` chars.
- **`usbipd 5.3.0` + `wsl.exe` in PowerShell 5.1:** Wrap native commands in `$ErrorActionPreference = 'Continue'` (`Invoke-NativeCapture`) and use `usbipd attach --wsl --busid <id>` (no distro arg; `--wsl <distro>` emits an info line to stderr).
- **Reserved Windows names:** Never create Windows files named `com1..com9.*`.
- **`COM4` protocol:** PID 1 emits async `HEARTBEAT uptime="..."` and `CATPLAY_L3B_DIAG ...` lines; skip them and match reply prefix / `SH_END rc=`.
- **`.NET TcpClient`:** Explicitly bind to `10.42.0.1` (`Ethernet 2` has `-SkipAsSource`), call `GetStream()` before closing, and omit `Shutdown(Send)` on receive-only sockets.
- **Target kernel/BusyBox:** Target `busybox` has NO `mtd*`/`ubi*`/`flash*`/`nand*`/`watchdog` applets; kernel has `CONFIG_MTD_UBI=y`, `CONFIG_UBIFS_FS=y`, `CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y`, `# CONFIG_MTD_UBI_BLOCK is not set`.

---

## 7. Next Execution Sequence

1. **Finish Phase 2B (live RO/RAM FEL proof):**
   - Diagnose `xfel read 0x0 0x10000` `usb bulk send error` (`phase2b-wsl.sh:204`), fix BROM dump handling, run unit tests (`phase2-runners`), restage updated script(s) to `jLap`, and execute `phase2b-wdt-fel.ps1` to capture a conclusive `phase2b-verdict.json` (`F35SQA001G` FEL cross-probe, `DEFAULT` + `ENTRY_0X20` WDT resets, `GP3` retention -> selects `5sfel` vs `gp2only`, `fel-catch-disarm.sh` hold).
2. **Audit `target-mtd-tool` (`fdaaa3d2`) on wakeup:**
   - Verify host C mock tests, ARM static binary (`readelf`, `objdump` ioctl constants & `secure_storage` refusal tests), and `SHA256SUMS`.
3. **Run Phase 2C (Stage-N1 RAM preview, zero NAND touches):**
   - Stage `pinned/{sunxi-spl.bin,u-boot.bin,stage-n1-ram-preview.fit}` into `C:\ProgramData\CatPlay\phase2-ro\pinned\` and execute `phase2c-ram-preview.ps1`.
   - Also verify `u-boot-f35sqa001g.bin` MTD partition recognition against live NAND read-only.
4. **Verify dual-pass backup manifest:**
   - Run `fel_spinand_raw_reader.py verify-dump-passes --jedec-id cd7171` against `C:\ProgramData\CatPlay\private-backups\v851se-f35sqa001g-raw-20261126\` via WSL.
5. **Phase 3 (Gated NAND Flash — `boot0` LAST, `secure_storage` UNTOUCHED):**
   - Build a **RAM-only flasher DTB/FIT** matching `board-nand-mtd.dtb` except `boot0` and `uboot` are writable while **`secure_storage@400000` (`0x00400000..0x00500000`) stays strictly `read-only;`**.
   - Boot the RAM-only flasher FIT, push `v851se_mtd_ubi_tool` over USB-NCM, and record pre-flash SHA-256 of `secure_storage` (`mtd2`).
   - Flash `fit_a` (`stage-n1-nand-mtd.fit`), initialize & populate `ubi` (`v851se_mtd_ubi_tool` UBI/UBIFS volumes `rootfs` + `persist` with verified `catplay` + AIC8800 Wi-Fi/BT hooks and runtime config), flash `uboot` (`uboot-proper-fit.itb`).
   - Pre-`boot0` chain check: boot `f35sqa001g-boot/out/u-boot-f35sqa001g.bin` from FEL and verify it loads & boots `fit_a` from NAND cleanly (`COM4` + USB-NCM + `ubi` mount).
   - Pack & flash `boot0` LAST via `pack_boot0_nand.py --stride full_page` (selected `5sfel` or `gp2only` SPL per Phase 2B verdict) + fixed mode; read back & SHA-256 verify `boot0`, `uboot`, `fit_a`, AND byte-identical `secure_storage`.
6. **Phase 4/5:**
   - Cold-boot verification (ask user to unplug/replug USB), confirm standalone NAND boot (`COM4` + USB-NCM + Wi-Fi/BT/CatPlay + FEL recovery path), then optionally evaluate post-bringup `audit/bt-uart2-fix.patch.proposed`.
7. **Periodic `orch` check-ins:**
   - Queue brief non-blocking FYIs to `mcp:launch:eebe62b0ede968cc459eb2bab1f2fd1b9b5887c182d419ce17ae96e031e5e0f0` at major milestones (Phase 2B/2C, pre-flash, post-flash/cold-boot).
