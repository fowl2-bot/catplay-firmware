# V851SE reference source lock

Pinned: **2026-11-18** (Australia/Melbourne). Purpose: preserve *which versions and paths* supported our NAND/boot/port conclusions. Recheck upstream for updates intentionally; do not silently substitute the default branch. This is a reference inventory, **not** a vendored BSP or tested recovery procedure.

| Repository | Branch | Exact revision | Role |
|---|---|---|---|
| [YuzukiHD/TinyVision](https://github.com/YuzukiHD/TinyVision) | `main` | [`356b94946a48`](https://github.com/YuzukiHD/TinyVision/tree/356b94946a4887b721423f41711c7bc94fe74a18) | Full Allwinner Linux 4.9.191, SPI-NAND driver, MTD ioctl implementation, V851SE board settings; fork/mirror candidate. |
| [DongshanPI/Yuzukilizard-v851s-TinaSDK](https://github.com/DongshanPI/Yuzukilizard-v851s-TinaSDK) | `master` | [`fbd6fc0f5ffe`](https://github.com/DongshanPI/Yuzukilizard-v851s-TinaSDK/tree/fbd6fc0f5ffe33223e11d6c5787d3a6f2b99b914) | V851S board-support overlay, bootloader configuration, older chip ID table. Not the whole vendor SDK. |
| [iglooom/aa-wireless-fw](https://github.com/iglooom/aa-wireless-fw) | `master` | [`10926ea4d780`](https://github.com/iglooom/aa-wireless-fw/tree/10926ea4d780169c5447f7d681e167e06bfec392) | Similar V851SE/AIC8800 adapter and nearly identical stock flash/UBI topology. |
| [apritzel/sunxi-fw](https://github.com/apritzel/sunxi-fw) | `main` | [`2e2aaf484efe`](https://github.com/apritzel/sunxi-fw/tree/2e2aaf484efe2fc0218561d2c4f231f7fd76fb34) | Existing offline Allwinner Boot0 and firmware-inspection utility. |
| [xboot/xfel](https://github.com/xboot/xfel) | `main` | [`445e8aefe691`](https://github.com/xboot/xfel/tree/445e8aefe6914c85817cc9bd1d201629364b0ec6) | Public `F35SQA001G` NAND ID and raw geometry; note helper mutates a protection feature register, so even ID probing requires command-path review. |
| [YuzukiHD/SyterKit](https://github.com/YuzukiHD/SyterKit) | `main` | [`61ac087b0ffd`](https://github.com/YuzukiHD/SyterKit/tree/61ac087b0ffdb82a7e6a5bf868948df14af381ca) | Open-source sun8iw21 bare-metal/DRAM/USB work; candidate later for RAM-only FEL investigation. |
| [DongshanPI/TinaSDK-Docs](https://github.com/DongshanPI/TinaSDK-Docs) | `master` | [`ab9a40d58a47`](https://github.com/DongshanPI/TinaSDK-Docs/tree/ab9a40d58a4709d9ab63ed8ea429c060004aaf4b) | SPI-NAND and UBI development guides. Prefer vendor docs before implementing low-level tooling. |
| [catplay-labs/catplay-firmware](https://github.com/catplay-labs/catplay-firmware) | `master` | [`9915e71a77e7`](https://github.com/catplay-labs/catplay-firmware/tree/9915e71a77e7075c6268e662b52c9b738dd1cb4f) | Firmware Yocto upstream; patch rather than replace. Our working fork already exists. |
| [catplay-labs/catplay](https://github.com/catplay-labs/catplay) | `master` | [`ca30c1365ea9`](https://github.com/catplay-labs/catplay/tree/ca30c1365ea9bad931143097079ea388243542f8) | Core CatPlay implementation. Reuse upstream components. |

## Complete upstream histories preserved on unrelated Git branches

On **2026-11-19**, full pinned upstream commit trees **and their original ancestry** were retained as separate, disconnected branches of this fork. These are **not** curated snapshots, forks with rewritten history, or CatPlay merges. Each branch tip equals the source commit SHA; all seven tip trees and at least one parent commit per repository were verified through the destination Git API against upstream. No device data or vendor backups were imported.

| Pinned source | Complete reference branch |
|---|---|
| TinyVision | [`references/tinyvision-356b949`](https://github.com/fowl2-bot/catplay-firmware/tree/references/tinyvision-356b949) |
| Dongshan V851S Tina overlay | [`references/dongshan-v851s-fbd6fc0`](https://github.com/fowl2-bot/catplay-firmware/tree/references/dongshan-v851s-fbd6fc0) |
| Similar AA wireless firmware | [`references/aa-wireless-10926ea`](https://github.com/fowl2-bot/catplay-firmware/tree/references/aa-wireless-10926ea) |
| sunxi-fw | [`references/sunxi-fw-2e2aaf4`](https://github.com/fowl2-bot/catplay-firmware/tree/references/sunxi-fw-2e2aaf4) |
| XFEL | [`references/xfel-445e8ae`](https://github.com/fowl2-bot/catplay-firmware/tree/references/xfel-445e8ae) |
| SyterKit | [`references/syterkit-61ac087`](https://github.com/fowl2-bot/catplay-firmware/tree/references/syterkit-61ac087) |
| TinaSDK Docs | [`references/tina-sdk-docs-ab9a40d`](https://github.com/fowl2-bot/catplay-firmware/tree/references/tina-sdk-docs-ab9a40d) |

Implementation: GitHub's Git References API accepted the external commit SHAs directly without transferring objects locally. Full commit trees and ancestry were then verified via the target repository API. This ability to reference cross-repository Git objects should be tested for future additions rather than assumed to be a documented guarantee. Keep these read-only reference branches immutable; if the upstream pin changes, create a *new* reference branch rather than moving an existing one. **Never merge the references into CatPlay's development branches.**

## Read these files first

**V851SE vendor kernel** — [TinyVision at locked revision](https://github.com/YuzukiHD/TinyVision/tree/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9):

- [`drivers/mtd/mtdchar.c`](https://github.com/YuzukiHD/TinyVision/blob/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9/drivers/mtd/mtdchar.c) — `mtdchar_readoob`, `MEMREADOOB64`; the Linux 4.9 path declares `mtd_oob_ops` without initialising `ops.len`. Plausible OOB ioctl defect, **not proven** against stock binary.
- [`drivers/mtd/awnand/spinand/sunxi-core.c`](https://github.com/YuzukiHD/TinyVision/blob/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9/drivers/mtd/awnand/spinand/sunxi-core.c) — physical-versus-simulated-page choice, `get_sys_part_offset()`, `aw_spinand_read_oob`.
- [`drivers/mtd/awnand/spinand/physic/id.c`](https://github.com/YuzukiHD/TinyVision/blob/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9/drivers/mtd/awnand/spinand/physic/id.c) — NAND ID table, doubling of physical page/OOB sizes in simulated multiplane mode.
- [`drivers/mtd/awnand/spinand/physic/ops.c`](https://github.com/YuzukiHD/TinyVision/blob/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9/drivers/mtd/awnand/spinand/physic/ops.c) — super-page mapped onto physical NAND accesses.
- [`drivers/mtd/awnand/spinand/sunxi-debug.c`](https://github.com/YuzukiHD/TinyVision/blob/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9/drivers/mtd/awnand/spinand/sunxi-debug.c) — read-only `/sys/nand_driver0/arch` chip model/ID, `/sys/nand_driver0/version` (only if present in stock).
- [`drivers/mtd/awnand/spinand/Kconfig`](https://github.com/YuzukiHD/TinyVision/blob/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9/drivers/mtd/awnand/spinand/Kconfig) — `AW_SPINAND_SIMULATE_MULTIPLANE`, OOB raw-spare defaults.
- [V851SE board config and DTS](https://github.com/YuzukiHD/TinyVision/tree/356b94946a4887b721423f41711c7bc94fe74a18/tina/device/config/chips/v851se/configs/tinyvision) — *reference board*, not the Yunlian board; do not copy pinmux blindly.

**Stock-compatible examples and tools:**

- [DongshanPI 2018 U-Boot sun8iw21p1 defconfig](https://github.com/DongshanPI/Yuzukilizard-v851s-TinaSDK/blob/fbd6fc0f5ffe33223e11d6c5787d3a6f2b99b914/brandy/brandy-2.0/u-boot-2018/configs/sun8iw21p1_defconfig).
- [V851SE/AIC8800 similar dongle boot logs](https://github.com/iglooom/aa-wireless-fw/blob/10926ea4d780169c5447f7d681e167e06bfec392/README.md): close match on nine UBI volumes and MTD layout; not a validated copy of *our* board.
- [sunxi-fw offline parser](https://github.com/apritzel/sunxi-fw/tree/2e2aaf484efe2fc0218561d2c4f231f7fd76fb34): check prior art before writing custom firmware parsers.
- [SPI-NAND development guide](https://github.com/DongshanPI/TinaSDK-Docs/blob/ab9a40d58a4709d9ab63ed8ea429c060004aaf4b/docs/SdkModule/Linux_SPINAND_DevelopmentGuide-02.md) and [offline SPI-NAND/UBI guide](https://github.com/DongshanPI/TinaSDK-Docs/blob/ab9a40d58a4709d9ab63ed8ea429c060004aaf4b/docs/SdkModule/Linux_Spinubi_OfflineBurning_DevelopmentGuide-02.md). **Read for understanding only; never run the flashing steps on our dongle.**

## Follow-up audit

- [2026-11-19 offline NAND / boot ROM / Wi-Fi research](V851SE-OFFLINE-RESEARCH-2026-11-19.md) compares exact model IDs, possible physical-block accounting, existing FEL boot paths and the latest AIC8800D80 SDIO AP gap.
- [Offline OOB ioctl source trace](V851SE-OOB-SOURCE-TRACE.md) follows the full dispatch through `mtdpart` into the Allwinner driver. This **does not** establish a defect in the installed stock binary.

## How we preserve and use it

1. **Keep this lock file and the analyses in our CatPlay fork.** Read [V851SE-BSP-PRIOR-ART.md](V851SE-BSP-PRIOR-ART.md), [V851SE-BACKUP-RECOVERY.md](V851SE-BACKUP-RECOVERY.md), and [V851SE-YUNLIAN-PORT.md](V851SE-YUNLIAN-PORT.md) before new board/driver/recovery work.
2. **Complete Git reference branches now exist for the seven relevant external sources** (table above). Prefer these verified, immutable original-history refs over duplicating files inside the CatPlay branch. Only fork separately when maintaining patches or mitigating another specific risk; do not vendor the giant BSP into the application tree.
3. **For repeatable local analysis**, fetch a chosen locked commit to an isolated checkout (or sparse checkout for a large repo). Do not checkout vendor branches into another agent's working tree; use a separately named folder/worktree. Reference snapshots must stay outside CatPlay's Git history unless a reviewed source import is actually necessary.
4. **Private, proprietary stock NAND data and backups are never references to copy into public GitHub.** Keep existing private Windows files private. Source-tree licences differ by component; preserve notices and verify permissions before copying vendor code, binaries or documentation.
5. **Prior-art gate:** search and read matching existing implementation + its history, compare against observed exact-device evidence, record source commit and gap, **then** decide whether to implement.

To revise a pin, make a small commit explaining what changed; do not silently follow `main`/`master`. GitHub Actions caches and temporary artifacts are acceleration, **not** source-of-truth storage.
