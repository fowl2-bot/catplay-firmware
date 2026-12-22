# V851SE #1066 acceptance-4 build receipt

**Status: one offline BitBake build of the merged `port/v851se-i2c` head completed on
`host:jlap-build`; build-only, NOT a boot, flash, NAND, hardware or release proof.**
Machine-readable data: [V851SE-991-BUILD-RECEIPT.json](V851SE-991-BUILD-RECEIPT.json).

This is the reproducible build receipt for acceptance check 4 of #1066 (follow-up to
#991), per the COO decision recorded in #1066 comment 5187. It measures the candidate
artifacts against the 8 MiB / 16 MiB / 32 MiB partition budgets defined in
[V851SE-BOOT-LAYOUT.md](V851SE-BOOT-LAYOUT.md).

## Claim, ownership and lease

- **Issue:** #1066 (`catplay-firmware`), owner of acceptance follow-through: CatPlay lead.
- **Claim:** workspace `ws-2964-qe7apr`, checkout `chk-2931-7m68zm`, executor
  `t3:orch-dispatch-254f2b5971573b3438d152c4f99fb1be91e583cd1c4b14f9ec1c2a14cb587641-thread`.
- **Host lease:** `host:jlap-build` (resource `L-3942-dsr6jj`), acquired before any
  build/execution work and released only after BitBake/Ninja were verified absent and
  the host setting was restored. No other worker's scope was touched.

## Source and tree

- Firmware head: **`5842ffbb6661d7600cc1ef68f164c7af3f18555b`** (merged `port/v851se-i2c`).
- `git status --porcelain` in the build tree was **empty** at launch.
- The previous build tree held `b50fcb5e` plus the ten local fixes of
  `build/v851se-991@0260330`. All ten file contents are **byte-identical in
  `5842ffb`** (checked path by path), so the dirty snapshot was fully superseded; it was
  preserved as `stash@{0}` before checking out the merged head, not discarded.
- U-Boot `3cb2cbbc` shallow tarball was used unchanged:
  `58,056,517 B`, SHA-256
  `4ebc25ddfa0a946988e0d46fb6bda9600223590430e8b7a347555c909bfa89d2`
  (identical before and after the build; the bare mirror is still absent and was not
  written).

## Preflight checks (before launch)

| Check | Value | Gate |
|---|---|---|
| Duplicate build PID | `build.pid` 278615, **not running** | pass |
| Competing processes | no `bitbake`, no `ninja` | pass |
| Free space on build host | 56.8 GiB (`/home`, 59,601,624 KiB) | >= 50 GiB |
| MemAvailable | 6,523,800 kB | >= 4 GiB |
| SwapFree | 3,079,312 kB | >= 1 GiB |
| Memory PSI full avg10 | 0.00 | < 1.0 |

## Exact build

```sh
source /home/fowl/v851se-991-build/config/env.sh
cd /home/fowl/v851se-991-build/build
bitbake -R /home/fowl/v851se-991-build/config/1066-post.conf \
        c2a-system-bundle virtual/bootloader virtual/dtb
```

- `BB_NO_NETWORK=1`, `BB_FETCH_PREMIRRORONLY=1`, `MACHINE=v851se-yunlian`,
  `DISTRO=c2a-musl`, `BB_NUMBER_THREADS=2`, `PARALLEL_MAKE=-j1`.
- Effective `meta-sunxi` revision in the BitBake configuration output:
  `HEAD:5842ffbb6661d7600cc1ef68f164c7af3f18555b`.
- Supervised operation: **`op-16672-s6p0av`**, Orch-held lease `L-3942-dsr6jj`.
- Run window: `2026-12-22T15:46:03Z` -> `2026-12-22T15:52:45Z`, **exit 0**.
- `NOTE: Tasks Summary: Attempted 3670 tasks of which 3527 didn't need to be rerun and
  all succeeded.` (87 warnings, no errors).
- Build log: 71,001 B, SHA-256
  `d191608bc2048ecac3c6167859e51e68c74b6d80263475f97b738737173fbb5b`
  (Orch operation log).

This was an **incremental** build over the existing sstate cache (3,527 tasks reused),
not a clean-room rebuild.

## Two recorded environment deviations

Both are required to make the build run at all; both are auditable and were undone or
kept outside shared state.

1. **Missing upstream source seeded once.** `wpa_supplicant-2.11.tar.gz` was absent from
   the shared download directory (the previous build never built wpa-supplicant; it is
   newly required after PR 885 restored it to the image). It was fetched once from the
   recipe's pinned upstream URL `https://w1.fi/releases/wpa_supplicant-2.11.tar.gz`,
   3,841,433 B, SHA-256
   `912ea06f74e30a8e36fbb68064d6cdff218d8d591db0fc5d75dee6c81ac7fc0a`
   - exactly the `SRC_URI[sha256sum]` in `wpa-supplicant_2.11.bb`. A private copy of
   the download directory plus that file was used (`dl-1066`, via a `--postread`
   config). **The shared mirror `/archive/991-jlap/downloads` was not written.**
   The build itself ran with `BB_NO_NETWORK=1`.
2. **Unprivileged-userns AppArmor restriction toggled for the build, then restored.**
   BitBake's per-task network isolation needs a user namespace; the host has
   `kernel.apparmor_restrict_unprivileged_userns=1`. It was set to `0` for the build
   and restored to `1` at `2026-12-22T15:53:08Z` (recorded in
   `logs/userns-restore.log`). This is the same runtime-only, reversible procedure the
   host's previous builds used; the final host state is unchanged.

## Measured artifacts (deploy timestamp `20261222154609`)

| Artifact | Bytes | Budget | Used | Headroom |
|---|---:|---:|---:|---:|
| `fitImage` (FIT: kernel + DTB only) | 3,739,627 | 8 MiB `uboot` read window | 44.58% | 4,648,981 B |
| EROFS system image (`erofs-lz4hc`) | 11,243,520 | 16 MiB `rootfs` | 67.02% | 5,533,696 B |
| persist UBI image | 3,932,160 | 32 MiB `persist` | 11.72% | 29,622,272 B |
| persist UBIFS (inside UBI) | 3,301,376 | - | - | - |
| SPL eGON | 57,344 | 1 MiB `boot0` (8 x 128 KiB slots) | - | - |
| U-Boot proper | 208,240 | - | - | - |

Key SHA-256 values (complete manifest in the JSON):

| Artifact | SHA-256 |
|---|---|
| `fitImage` | `cff62ddcd0ede61c584611b1bcf321a39d59bf774b9a250e29c7ad3157dd6f6a` |
| `fit-image.its` | `1919ba30d9ec7e07ae4694afbd0da697ccc39b071ed7d66878fa1bd30ccec35d` |
| EROFS system image | `e256f82c5fa1ca388d3b6236b7766c13d5fe417ccb663b5c7e23a72bb1509417` |
| persist UBI | `616e5eb0a019d322dc76fd3b7f0398e5f64ba9003617ef3f43ea3d610ac7c9cd` |
| persist UBIFS | `b2f3fd679596069807f8188abc4f0e3b9c48a322e52e1410eb4fcd275396eab4` |
| board DTB | `30e93128a850f8f0b5c00a8872869c584a20ed074e751f80f28fcf83cc5f05bf` |
| kernel `linux.bin` / `zImage` | `7b65cac395db2a1aa74eda08a3182264beb125b367e94d83081169a499b87869` |
| SPL eGON | `4fe4d9c1fb62e849bc23ca9831ecf9cb6392ed9855befd35199596cc4172cacb` |

### FIT structure and payloads

`.ci/v851se-fit-hashes.py` verified the FIT's own hash nodes against the real payloads:

- `kernel-1`: 3,705,336 B, SHA-256 `7b65cac3...87869` (crc32 verified)
- `fdt-v851se-yunlian.dtb`: 32,936 B, SHA-256 `30e93128...5bf` (crc32 verified)
- 1 boot configuration, 2 hash nodes, **no ramdisk image** in `/images`
  (`fit-image.its` contains only `kernel-1` and the DTB).
- `fit_signature_verified: false`, `not_flashable: true`.

The EROFS superblock magic at offset 1024 (`0xe0f5e1e2`), the UBI magic (`UBI#`) and the
UBIFS magic (`0x06101831`) were also checked directly on the produced images.

## Root-medium proof re-run on the built head

```sh
python3 .ci/v851se-root-medium-proof.py --report /tmp/root-medium.json
# V851SE root-medium candidate layout PASS; physical root and flashability NOT VERIFIED
```

Report highlights: effective bootargs
`console=ttyS0,115200 root=/dev/mtdblock_bbt_ro2 rootfstype=erofs ro`; root partition
`rootfs` (MTD2); FIT read window exactly the `uboot` partition (1 MiB offset, 8 MiB
window); console UART0 on PH9/PH10, BT UART2 not the console; NAND geometry
4096 B page / 128 B OOB / 256 KiB erase / 128 MiB; persist UBI 128 PEBs, LEB 253,952 B,
124 usable PEBs, volume `persist`.
`rootfs_bootability_verified: false`, `flashable: false`,
`status: PASS_SOURCE_CANDIDATE_LAYOUT_NOT_BOOTABLE`.
`.ci/check-v851se-config.py` also passes.

## Runtime components invoked by the boot path (acceptance 3)

From the produced initrd manifest (55 entries): `wpa-supplicant 2.11-r0`,
`wpa-supplicant-cli`, `wpa-supplicant-passphrase`, `wpa-supplicant-plugins`,
`hostapd 2.11-r0`, `catplay`, `catplay-g-iphone`, `carlinkit-init`,
`carlinkit-otalib`, `kernel-module-g-iphone-7.2.13-c2a`. The `/persist` mount path is
covered by the partition map and UBI volume name above.

## Remaining gaps (unchanged by this receipt)

- Physical SPI-NAND ID, ECC/OOB layout, bad-block map, BootROM scan and a tested restore
  path remain unproven; nothing was booted or flashed.
- Actual boot on hardware, UART pad access, UDC/MFi wiring and measured CMA placement
  under 64 MiB need hardware evidence.
- No flashing or OTA bundle is defined for these partitions.
- Regulatory country is source policy (`DEFAULT_REGULATORY_COUNTRY = "AU"` in this head),
  not RF or compliance validation.
- Keep #991 open until real acceptance.
