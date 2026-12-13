# ISSUE-436 / Stage 6C — Linux 7.2.15 and SDIO reset opt-out assessment

**Date:** 2026-12-01  
**Status:** Documentation-only offline source assessment. No kernel build, no device access, no hardware/flash/production change.  
**Workspace:** `ws-212-07rrte` (`chk-209-cmsbjg`, `catplay-firmware`)  
**Branch:** `orch/ws-212-07rrte`  
**Pinned base:** `809bbd2e3b2e83ae56ab78b52ce6b7817c5dc883` (`ISSUE-419 Stage 7: firmware: remove the obsolete c2rv kernel bundle`)  
**Scope refs:** ISSUE-436, ISSUE-434 (V851SE Stage 6 coordinator), ISSUE-419 Stage 1 S6 inventory

## 1. Assessed upstream commits

Both commits are present in the local git object store and were inspected with `git show --unified=3`.

| Upstream commit | Subject | Files | Inventory disposition |
|---|---|---:|---|
| `13cea2d47d981d5937fd26f0f78ac4925b9f7d1f` | `kernel: update linux-sunxi to Linux 7.2.15` | 1 | S6 defer/skip — would supersede pinned 7.2.13-c2a kernel |
| `ed54e5df996db7c766fea2265ddabd7abe73ead3` | `kernel: add per-host opt-out of the initial SDIO reset` | 7 | S6 defer — per-host SDIO reset patch requires editing the protected kernel recipe |

Source: [evidence/upstream-v0.34.0-commits.md](evidence/upstream-v0.34.0-commits.md), rows 3 and 46.

## 2. Current pinned local state (809bbd2)

Authoritative local kernel pin is [meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb](../../../meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb):

- `LINUX_VERSION = "7.2.13"`
- `KBRANCH = "linux-7.2.y"`
- `SRCREV = "3c172eede0d6b889ead876f45cc843070209208f"`
- `LOCALVERSION = "-sunxi"`
- `C2A_KERNEL_EXTRA_CONFIG[CONFIG_LOCALVERSION] = '"-c2a"'` (after `kernel-broken-version-c2a` inherit; quoted so Kconfig keeps the suffix)
- Effective release contract: `7.2.13-c2a` (see comment in recipe and `tools/v851se-wireless/radio_kernel_release.py`)

The recipe carries a large local patch queue (70+ `SRC_URI:append` entries at 809bbd2), including V851S/V821/V853 bring-up, USB/DWC2/CarPlay, MMC host quirks, SPI NAND/NOR, crypto/CE, DMA, watchdog/reset, sunxi clocks/pinctrl/phy, and DT payloads. Kernel/U-Boot recipe and V851SE boot artifacts are protected by ISSUE-419 Stage 1 never-touch policy.

Relevant local MMC/SDIO-touching patches currently carried:

| Local patch | Area | SDIO reset interaction |
|---|---|---|
| `drivers/mmc/host/0001-mmc-sunxi-support-optional-MBUS-clock.patch` | `sunxi-mmc` host | No direct overlap with MMC core SDIO reset path. |
| `drivers/mmc/host/0002-mmc-sunxi-add-explicit-maximum-descriptor-length-quirk.patch` | `sunxi-mmc` host | No overlap. |
| `drivers/mmc/host/0004-mmc-sunxi-allow-controller-specific-DMA-trigger-levels.patch` | `sunxi-mmc` host | No overlap. |
| `drivers/mmc/host/0005-mmc-sunxi-add-V821-SMHC-v5p3x-support.patch` | `sunxi-mmc` host | No overlap. |
| `carplay/usb/0031-usb-core-set-USB_PORT_QUIRK_OLD_SCHEME-and-USB_PORT_QUIRK_FAST_ENUM-quirks-on-dwc2-root-hub.patch` | USB core, not MMC | Different subsystem. |

No current local patch touches `drivers/mmc/core/core.c`, `drivers/mmc/core/host.c`, or `include/linux/mmc/host.h` SDIO reset behavior. `grep` over `linux-sunxi_git.bb` shows no mmc/core patch entry.

## 3. Commit 13cea2d4 — Linux 7.2.13 -> 7.2.15

### 3.1 Exact upstream delta

`13cea2d4` changes only [meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb](../../../meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb):

```diff
-LINUX_VERSION = "7.2.13"
+LINUX_VERSION = "7.2.15"

 KBRANCH = "linux-7.2.y"
-SRCREV = "3c172eede0d6b889ead876f45cc843070209208f"
+SRCREV = "497791a0a96b866d90add64041c47acdff49cae6"
```

No kernel patch files are added/removed by this commit. It is a stable upstream base bump only.

### 3.2 Source applicability to 809bbd2

- **Direct recipe applicability:** High, but not a clean semantic cherry-pick under ISSUE-419 policy because `linux-sunxi_git.bb` is a protected kernel recipe (Stage 1 never-touch for S6). Applying it means an explicit, reviewed kernel-pin supersession.
- **Patch queue applicability:** Unknown without build/apply test. The local queue has 70+ patches against 7.2.13; moving to 7.2.15 carries normal stable-series backport/rebase risk. Risk is concentrated in areas touched by both local patches and stable fixes (MMC, USB, DWC2, sunxi clocks/DMA/crypto, MTD SPI NAND). No source-apply test was run.
- **Localversion contract:** Must preserve `CONFIG_LOCALVERSION="-c2a"` and the quoted extra-config handling. Bumping `LINUX_VERSION` changes the kernel release to `7.2.15-c2a` unless intentionally overridden; this is an intentional ABI/version change, not a silent reset.

### 3.3 Relevant fixes / benefit assessment

- **Potential benefit:** picks up Linux stable fixes between 7.2.13 and 7.2.15. This assessment did not fetch or audit the upstream 7.2.14/7.2.15 changelogs/source diff; benefit is plausible but unquantified.
- **Specific relevance to V851SE SDIO/AIC8800:** not established by source evidence in this workspace. ed54e5df is a separate functional fix; 13cea2d4 alone does not add the SDIO reset opt-out.
- **Cost/risk:** moderate to high. Any kernel base bump invalidates prior kernel build confidence, requires revalidation of all local patches, rebuilds out-of-tree modules, and can move behavior in sensitive subsystems.

### 3.4 ABI / artifact implications

| Surface | Implication | Severity |
|---|---|---|
| Kernel release / vermagic | `7.2.13-c2a` -> `7.2.15-c2a` changes `UTS_RELEASE`; out-of-tree modules (AIC8800 BSP/fdrv/btlpm, hci-uart, etc.) must be rebuilt against the new kernel. | High |
| Module packaging | `tools/v851se-wireless/radio_kernel_release.py` validates `7.2.13...` releases; it will reject `7.2.15-c2a` unless updated. `tools/check-v851se-radio-repin.py` and related tests likely encode 7.2.13 assumptions. | High |
| FIT/kernel artifact hashes | Kernel image/initramfs/FIT hashes will change. Protected artifact baselines in Stage 1 evidence must not be overwritten; new hashes require explicit reviewed supersession. | High |
| Boot contract | Boot chain remains FIT-only; no Boot0/U-Boot source change in 13cea2d4 itself, but rebuilt kernel FIT is a different artifact requiring full boot validation. | Medium |
| DTB ABI | No DTB source change in 13cea2d4 itself; kernel-side binding behavior can still change across stable releases. | Medium |
| Yocto sstate/cache | Kernel version/SRCREV change invalidates kernel sstate and downstream module sstate. | Medium (build cost) |

## 4. Commit ed54e5df — per-host SDIO reset opt-out

### 4.1 Exact upstream delta

`ed54e5df` adds:

1. **New kernel patch** `meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/mmc/core/0001-mmc-core-allow-skipping-initial-SDIO-reset.patch`:
   - Adds `MMC_CAP2_NO_SDIO_RESET` (`1 << 29`) in `include/linux/mmc/host.h`.
   - Parses `no-sdio-reset` DT boolean in `drivers/mmc/core/host.c:mmc_of_parse()`.
   - In `drivers/mmc/core/core.c:mmc_rescan()` initial SDIO probe, skips `sdio_reset(host)` when `MMC_CAP2_NO_SDIO` or `MMC_CAP2_NO_SDIO_RESET` is set.
   - Documents property in `Documentation/devicetree/bindings/mmc/mmc-controller-common.yaml`.
   - Patch states: "Limit the quirk to card detection; retain the SDIO recovery and reinitialization resets." Upstream-Status: Pending.

2. **Recipe wiring** in `linux-sunxi_git.bb`: appends the new patch near top of SRC_URI.

3. **DTS opt-in** on dedicated Wi-Fi hosts:
   - `sunxi-dtb/files/ak3918av130-aic8800d80.dts` (`+no-mmc`, `+no-sdio-reset`)
   - `sunxi-dtb/files/v553-aic8800d80.dts` (`+no-sdio-reset`)
   - `sunxi-dtb/files/v821b-rtl8733bs.dts` (`+no-sdio-reset`)
   - `sunxi-dtb/files/v851s3-aic8800d80.dts` (`+no-sdio-reset`)
   - `sunxi-dtb/files/x1600-aic8800d80.dts` (`+no-mmc`, `+no-sdio-reset`)

### 4.2 Problem/fix assessment

The patch addresses a plausible failure mode: soldered SDIO Wi-Fi modules can fail to respond to the preliminary CMD52 reset during initial card detection, causing timeout/detection failure. Skipping only the initial detection reset, while retaining recovery/reinit resets, is a narrow and defensible quirk when board power sequencing already guarantees reset state.

Relevance to V851SE Yunlian: **plausible but not hardware-confirmed here**. The V851SE Yunlian board uses a dedicated AIC8800D80 SDIO Wi-Fi host on `mmc1` with `no-mmc; no-sd; non-removable; mmc-pwrseq; keep-power-in-suspend; cap-sdio-irq` ([v851se-yunlian.dts](../../../meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts), lines ~190-204). This matches the class of fixed Wi-Fi hosts where the opt-out is intended. However, no device test/log evidence is included in this assessment; do not claim it fixes an observed V851SE defect without bench evidence.

### 4.3 Patch compatibility / applicability

| Check | Result | Notes |
|---|---|---|
| Touches protected kernel recipe | Yes | `linux-sunxi_git.bb` is protected under ISSUE-419 never-touch / S6. Needs explicit reviewed supersession or carefully scoped split. |
| Overlaps local mmc/core patches | None found | No local patch in `linux-sunxi_git.bb` touches `drivers/mmc/core/*` or `include/linux/mmc/host.h`. |
| Overlaps local mmc/host patches | No direct conflict | Local sunxi-mmc host patches are in `drivers/mmc/host/sunxi-mmc.c`; ed54e5df is MMC core generic logic. |
| Kernel version dependency | Low | Patch context is against mmc core APIs present in 7.2.y stable; likely applies to 7.2.13 and 7.2.15 alike. **Not apply-tested.** |
| DTB path compatibility | **Needs adaptation** | Upstream commit edits `meta-sunxi/recipes-kernel/sunxi-dtb/files/*` (Stage 4 common DTB layout). Current 809bbd2 uses `meta-sunxi/recipes-kernel/v851s3-dtb/files/*`. Direct cherry-pick will not hit current V851SE/Yunlian DT paths. |
| V851SE Yunlian coverage | Missing in upstream commit | Upstream touches `v851s3-aic8800d80.dts` and `v553-aic8800d80.dts` in sunxi-dtb, but not `v851se-yunlian.dts`. A V851SE-aware port must evaluate/add `no-sdio-reset` to [v851se-yunlian.dts](../../../meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts) mmc1 only with board-specific power-sequence justification. |
| AIC8800 driver interaction | Low/moderate | AIC8800 is an out-of-tree SDIO driver; skipping initial CMD52 reset before detection changes early probe timing. Could help or expose latent sequencing assumptions. Requires module rebuild + runtime validation. |

### 4.4 DT binding semantics

- Property: `no-sdio-reset` (boolean, `mmc-controller-common.yaml`).
- Meaning: skip SDIO software reset before card detection; use only when board power sequence guarantees SDIO device starts in reset state. Recovery/reinit SDIO resets are retained.
- Scope: per-host opt-in; default behavior unchanged when property absent.
- Compatibility: additive DT property. Older kernels without the patch will ignore unknown DT properties in general parsing? Linux DT binding/property presence is harmless unless consumed; the patch is needed in kernel to act on it. Adding property to DTS before kernel supports it is a no-op but may mislead; add property and patch together.

### 4.5 ABI implications

| Surface | Implication | Severity |
|---|---|---|
| Kernel internal cap bit | Adds `MMC_CAP2_NO_SDIO_RESET` at bit 29 in `host->caps2`. Internal kernel API/flag; no userspace ABI. | Low |
| Out-of-tree modules | MMC core behavior change only when DT opt-in set; no symbol/version signature change expected. Still rebuild modules if kernel release changes. | Low/Medium |
| DTB | New optional property; backward compatible at binding level. | Low |
| Runtime behavior | For opted-in hosts, initial CMD52 reset is skipped. This can change SDIO enumeration timing and failure modes. | Medium (needs validation) |

## 5. Candidate patch sequence (source-only, no build)

This is a proposed sequence for a future reviewed integration branch/workspace. It does **not** authorize S6 execution, kernel rebuild, artifact promotion, or hardware testing.

1. **Precondition/gate checks (before any edit):**
   - Confirm operator authorization for S6 kernel-recipe touch (protected file) and target kernel version.
   - Capture current protected artifact hashes and `git diff --exit-code` baseline for never-touch files.
   - Confirm whether goal is "7.2.15 bump" only, "SDIO reset opt-out" only, or both.

2. **If taking ed54e5df only (preferred minimal-risk path):**
   - Port patch file `drivers/mmc/core/0001-mmc-core-allow-skipping-initial-SDIO-reset.patch` into `meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/mmc/core/`.
   - Add `SRC_URI:append` in `linux-sunxi_git.bb` (protected-file edit; document justification).
   - Evaluate DTS opt-in for `v851se-yunlian.dts` under `meta-sunxi/recipes-kernel/v851s3-dtb/files/` (not sunxi-dtb path). Add `no-sdio-reset` only on mmc1 if power-sequence review supports it.
   - Optionally port the same property to `v851s3-aic8800d80.dts` / `v553-aic8800d80.dts` in v851s3-dtb for consistency, with explicit note that those boards are not the Yunlian target.
   - Do **not** edit sunxi-dtb paths absent in this tree; track Stage 4 path migration separately.

3. **If taking 13cea2d4 (kernel bump):**
   - Bump `LINUX_VERSION`/`SRCREV` in `linux-sunxi_git.bb` as explicit reviewed supersession.
   - Update `tools/v851se-wireless/radio_kernel_release.py` release validation/pattern if it hard-codes `7.2.13`.
   - Audit/update any tests/scripts pinning `7.2.13-c2a` or `7.2.13`.
   - Rebuild kernel + all out-of-tree modules in isolated build environment; compare config, module vermagic, DTB outputs, FIT hash.
   - Run full patch queue apply check; fix any 7.2.13->7.2.15 context conflicts.

4. **If taking both:**
   - Apply 13cea2d4 bump first or together; ensure ed54e5df mmc-core patch applies cleanly on selected 7.2.y base (expected clean for both 7.2.13/7.2.15).
   - Revalidate combined patch order.

5. **Documentation / evidence:**
   - Record exact old/new `LINUX_VERSION`, `SRCREV`, kernel release string, and artifact hashes.
   - Update Stage 1/6C docs with actual results; do not mark hardware gates passed without evidence.

## 6. Validation gates (required before promotion)

No gate below was executed in this assessment.

### Source gates (can run offline, no heavy build)

- `git diff --check`
- `git diff --exit-code 809bbd2 -- <ISSUE-419 never-touch paths>` except explicitly authorized kernel-recipe/DTS edits, each listed in commit message.
- `python3 .ci/v851se_boot_failure_recovery_contract.py --json`
- `python3 .ci/boot/check-v851se-boot.py --json`
- `python3 .ci/check-v851se-config.py`
- `python3 -m unittest discover -s .ci/tests -p 'test_*.py' -q`
- `python3 -m unittest discover -s .ci/boot -p 'test_*.py' -q`
- `python3 -m unittest discover -s tools/v851se-wireless -p 'test_*.py' -q`
- `python3 tools/check-v851se-radio-repin.py --help` / any repo-pinned radio release checks after updating expected release.
- `sha256sum -c docs/agents/v851se/upstream-v0340/evidence/protected-artifacts.sha256` (or equivalent) for protected external artifacts.

### Patch/apply gates (requires kernel source fetch, no device)

- `bitbake -c patch linux-sunxi` / equivalent kernel patch-apply in isolated build dir.
- Verify generated `.config` contains `CONFIG_LOCALVERSION="-c2a"` and expected MMC/SDIO options.
- Confirm `kernel.release` is `7.2.15-c2a` if bumped, or remains `7.2.13-c2a` if only ed54e5df is ported.

### Build gates (isolated, heavy - not run here)

- Kernel build + modules build for V851SE target.
- Rebuild out-of-tree AIC8800/Wi-Fi/BT modules against new kernel headers.
- FIT/DTB build; compare DTB decompilation for mmc1 node (`no-sdio-reset` present only where intended).
- Confirm no unexpected Kconfig drift (`olddefconfig` review).

### Hardware/runtime gates (explicit operator authorization required - not run)

- Boot V851SE Yunlian with candidate kernel FIT via authorized recovery path.
- Verify SDIO AIC8800 enumeration, firmware load, Wi-Fi/BT basic function.
- Compare dmesg for mmc1/sdio reset timing and absence of regressions.
- Confirm watchdog, FEL/recovery hooks, overlay/persist, USB gadget diagnostics unchanged.
- No NAND/Boot0/U-Boot/secure_storage writes.

## 7. Rollback gates / criteria

Rollback the candidate immediately (do not promote) if any of these occur:

- Any protected artifact hash changes without explicit supersession record.
- `CONFIG_LOCALVERSION` loses `-c2a` or kernel release/vermagic drifts unexpectedly.
- Patch queue fails to apply or requires semantic conflict resolution in protected boot/crypto/MMC/USB areas without reviewed rationale.
- Kernel/modules build fails for V851SE target.
- AIC8800/SDIO Wi-Fi fails to enumerate, regresses, or requires power-sequence changes not justified by board evidence.
- DTB diff shows unintended mmc/usb/pinctrl/regulator changes.
- Boot, watchdog, recovery, or persist contracts regress.
- Any test in source/boot/wireless suites regresses.

Rollback method: keep candidate on isolated integration branch only; do not merge into `port/v851se-i2c` or default branch; revert candidate commits or drop branch; retain pinned 7.2.13-c2a artifacts as authoritative.

## 8. Recommendation / reuse estimate

| Option | Reuse/cost | Recommendation |
|---|---|---|
| **A. Take 13cea2d4 only** | Low edit cost, moderate/high validation cost. No direct SDIO reset fix. | **Not recommended alone** for ISSUE-436 goal; only as part of deliberate kernel maintenance window with full rebuild/validation. |
| **B. Take ed54e5df only, adapted to v851s3-dtb** | Low/medium edit cost (1 patch file + recipe append + 1-3 DTS lines). Medium validation cost (kernel rebuild + AIC8800 runtime check). | **Preferred candidate** if SDIO initial-reset timeout is observed on Yunlian. Port carefully; do not copy sunxi-dtb paths blindly. |
| **C. Take both** | Medium edit cost, high validation cost. | **Defer** until B is validated on hardware or a separate kernel maintenance window is authorized. |
| **D. Defer both (current state)** | Zero immediate cost; leaves potential SDIO fix untested. | **Acceptable default** absent observed SDIO reset defect or authorized kernel rebuild window. |

Estimated implementation effort (source-only PR): ~0.5-1 day for Option B source port + docs/tests updates; +1-2 days isolated build validation; hardware validation requires authorized bench window and is not scheduled here.

## 9. Limitations

- No kernel source checkout, no `git am`/patch-apply test, no kernel build, no module build, no FIT/DTB rebuild.
- No Linux 7.2.14/7.2.15 upstream changelog audit was performed; 13cea2d4 benefit is unquantified.
- No V851SE hardware, SDIO logs, or AIC8800 runtime evidence.
- ed54e5df was inspected as upstream commit object in local git store; applicability to 7.2.13 is inferred from patch context, not proven.
- This assessment does not authorize editing protected kernel/U-Boot recipes or promoting artifacts.

## 10. Evidence index

- `git show --stat --oneline 13cea2d47d981d5937fd26f0f78ac4925b9f7d1f`
- `git show --unified=3 13cea2d47d981d5937fd26f0f78ac4925b9f7d1f -- meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb`
- `git show --stat --oneline ed54e5df996db7c766fea2265ddabd7abe73ead3`
- `git show --unified=3 ed54e5df996db7c766fea2265ddabd7abe73ead3` (patch + recipe + DTS hunks)
- [meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb](../../../meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb)
- [meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts](../../../meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts)
- [meta-sunxi/recipes-kernel/v851s3-dtb/files/v851s3-aic8800d80.dts](../../../meta-sunxi/recipes-kernel/v851s3-dtb/files/v851s3-aic8800d80.dts)
- [tools/v851se-wireless/radio_kernel_release.py](../../../tools/v851se-wireless/radio_kernel_release.py)
- [docs/agents/v851se/upstream-v0340/STAGE-1-HISTORY-AND-PLAN.md](STAGE-1-HISTORY-AND-PLAN.md)
- [docs/agents/v851se/upstream-v0340/evidence/upstream-v0.34.0-commits.md](evidence/upstream-v0.34.0-commits.md)
