# CatPlay firmware status

**As of 2026-12-09.** Concise index of verified evidence boundaries for the
V851SE/CatPlay firmware work. It records historical observations only and makes
**no claim about the current state of any dongle**. The device observations cited
here are from 25-26 November 2026 and are not a live status.

## Status summary

| Area | Status | Boundary |
| --- | --- | --- |
| V851SE NAND boot | **Verified (last observed)** | Standalone NAND boot of the pinned diagnostic CatPlay payload (gp2only Boot0, U-Boot mtd1, fit_a mtd3, UBI rootfs/persist). |
| USB COM4 (CDC-ACM) | **Verified (last observed)** | Kernel console and shell over the USB ACM port. |
| USB NCM | **Verified (last observed)** | `usb0` 10.42.0.2/24 against host 10.42.0.1/24. |
| Bluetooth HCI | **Verified (last observed)** | AIC8800D80 HCI at 115200 on both sides; `hci0` present with no `0x0c03` timeout after the BT fix. |
| Wi-Fi AP | **Partially verified** | One end-to-end run saw association, WPA2 authentication, a DHCP lease and ping. A later clean boot associated without DHCP, so reproducibility is unresolved. |
| CatPlay application | **Not verified** | Daemon start and MFi self-test were observed; no end-to-end CatPlay/CarPlay test exists. |
| Production firmware image | **Unverified** | The NAND boot used the pinned diagnostic payload; no production image is verified to boot. |
| Physical recovery / restore | **Unverified for production** | A FEL round trip was exercised in the diagnostic setup, but no independently tested production restore exists; the backup/recovery gate is still incomplete. |
| AX1800 | **Unknown** | No AX1800 device state was established. Private vendor reference packages are not device evidence. |

"Verified" means an observation was recorded with primary evidence in the
pointers below. It does not mean the behaviour is reproducible on every boot or
still true now.

## Evidence pointers

- Orch issues (catplay-firmware, closed): **#283** (RAM smoke test, closed
  cancelled; later NAND-boot report), **#284** (Wi-Fi AP rehearsal; partial
  reproducibility), **#308** (recovery of NAND bring-up source and evidence).
- Source/evidence checkpoint **`88ef195b8f865d588e0a5801e2191610cba30f63`** in
  this repository, under `tools/v851se-nand-bringup/`:
  - `CHECKPOINT.md` - scope and limits of the recovery checkpoint.
  - `HANDOFF-LIVE.md` - last observed device state, BT fix and Wi-Fi notes.
  - `WIFI-BT-FIX-EVIDENCE.md` - Wi-Fi/BT root-cause analysis.
  - `phase3-flasher/out/evidence/` - raw records, including
    `btfix-nand-flash-and-boot.txt`, `gp2-cold-boot.log`,
    `wifi-ap-verification-live.txt`, `gp2-explicit-recovery.txt`,
    `phase2c-verdict.json` and `backup-verification.json`.
- `docs/V851SE-BACKUP-RECOVERY.md` - backup/recovery gate, currently **not complete**.
- `docs/V851SE-BOOT-CONTRACT.md` - offline boot/restore contract, **NOT FLASHABLE**.

### Private vendor reference (not redistributed)

Firmware-package provenance is the private `catplay-reference` repository
(`/data/workspace/catplay-reference` on the orchestration host): `README.md`,
`vendor/firmware/README.md`, `vendor/metadata/firmware-inventory.json` and
`SHA256SUMS`. These are unchanged private vendor reference packages, not CatPlay
releases or raw device backups. The hashes identify files only; they do not prove
device contents or flash compatibility.

| Reference file | Bytes | SHA-256 |
| --- | ---: | --- |
| `v851se/se_202507291728.swu` | 22,881,280 | `f85bf6c8630376fe52619d6de5dc9a31c7b1a046dd8873bb60c6837e3b085c60` |
| `ax1800/ax_202510270944.swu` | 15,274,048 | `300a6b2048270c0bd8ffd9ff58d7f125407f117188ef4125151433ceff4fb89f` |
| `ax1800/ax_202603120932.swu` | 15,593,536 | `ecf63d9e6d878a020fb7e204d9407c213d379eebee661816ae09de2ae9eac22e` |

Do not copy these packages into this repository or redistribute them.

## Next actionable offline steps

1. Re-run the Wi-Fi AP rehearsal from a clean NAND boot to establish whether DHCP
   is reproducible (device work needs a new exclusive Orch claim).
2. Build target BlueZ/dbus offline and verify the `hci0`/alias path before any
   iPhone pairing bench.
3. Complete recovery-grade NAND evidence (OOB/spare, bad-block map, chip ID) and
   an independently tested restore procedure before calling any image production-ready.
4. Validate a generated production FIT privately with `.ci/boot/check-v851se-fit.py`
   and resolve the rootfs/bootargs policy.
5. Treat AX1800 as a separate board: obtain device evidence before using any
   AX1800 or AX1800M reference package.

No flashing, hardware, firmware-bench or production action is authorised or
implied by this document.
