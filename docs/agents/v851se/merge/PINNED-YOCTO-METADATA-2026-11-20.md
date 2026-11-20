# V851SE pinned Yocto provisioning and effective metadata — 2026-11-20

**Integration-owned, disposable review only. NOT target-built, bootable or flashable.**

## Scope and source provenance

Reviewed the coordinator's `port/v851se-i2c@047d871`, then its later `@e1cec61` outbox/inbox. The latter authorises **kernel worker only** to pursue one bounded `virtual/kernel`/board DTB/gadget build under `/data/workspace/v851se-kernel-target-trial-20261120`, `BB_NUMBER_THREADS=1`, `PARALLEL_MAKE=-j1`, 70 GiB scratch cap, >=50 GiB free. **Integration will not start a competing kernel or full-image BitBake build.** User-requested one-shot stock USB work is exclusively owned by the USB worker; second trial outcome remains **unknown** without Windows host logs.

This review branch `test/v851se-integration-morning-20261120`, from prior reviewed `cc889eb`, merges **runtime firmware** `55d5eb5ed56c` (native turbojpeg host work documented) and **stock USB** `b885fe42de97` (offline scripts, never executed by integration) by normal non-squash merges. Previously reviewed boot `2920d00f418e`, kernel `110fe8a65076`, wireless `866e9e432860`, original integration `dc29b07a8bd5` histories remain ancestors. Concurrent kernel `89c386e5` (build-trial coordinator notification) and stock USB `eb24b1a26aa7` (second-trial forensics) advanced *after* this snapshot and have **not** been silently imported. No staging, coordinator, worker branch or live device writes. Staging `963ee54a52d7` stays frozen pending coordinator review.

Fetched seven **exact `.gitmodules` commit pins** from read-only public Git, into independent untracked `/data/workspace/v851se-pinned-yocto-sources-20261120/` without changing/initialising the firmware worktree submodules:

| Source | Exact pinned commit |
|---|---|
| BitBake 2.18 | `acfe02fa38b5da9e6a36c6cedcf91d4fcbefbfbd` |
| OpenEmbedded-Core | `5d1aa5c806c061a2994f4decb59016610f093213` |
| meta-clang | `ef0d22f21910a0c30c967eeb17d8f209806e2d81` |
| meta-openembedded | `14282a02be9c74a1276a7cda7d6c89e054699a11` |
| meta-freescale | `2245584775b04e393c6d36daa19037d17e295352` |
| meta-rust | `4751b33ae8aa03a901941454461391dcf80c2988` |
| meta-lts-mixins-rust | `00c30d00f7377ee426b017bb46dd8c4c7eeea03b` |

These 7 public source checkouts use ~126 MiB. All commits were compared with the repository's gitlinks; **no moving branch substitute** was used.

## Real pinned BitBake metadata evaluation

Built a user-owned, private parse environment under `/data/workspace/v851se-pinned-yocto-build-20261120/`. Layer root `source/` symlinks exact pinned external layers and **this disposable** integration firmware layers; `conf/` copies the repository's `.ci/config/{bblayers,local}.conf`, with `C2A_LAYER_DIR` remapped to the isolated source root and machine `v851se-yunlian`. No system packages, sudo, container, cgroup changes or live HAOS changes. Provisioned the missing native `en_US.UTF-8` locale using Debian's locale files and `localedef` under a **private LOCPATH**; `LOCPATH` is passed explicitly to BitBake's server. Downloaded/extracted missing **native** build tools (bzip2, cpio, chrpath, diffstat, file, gawk, patch, zstd, xz, wget, cpp, g++ and required matching glibc headers/libs) into a **private** Debian 12 host sysroot, reusing boot's existing native linker/GCC internals. An isolated `g++` wrapper compiled and **linked a genuine C++20 STL smoke** and passed OE-Core's actual C++ sanity check without disabling its checks. Private activation script is `/data/workspace/v851se-pinned-yocto-build-20261120/activate-private-bitbake.sh`. Only source/cache/build files under `/data/workspace` were changed.

For recipe checksums only, generated **Git-ignored reproducible source archives** from a *separate, clean* pinned CatPlay engine clone `catplay.git@490b7a9ebc4ba6cf2bd4a2a8fb9935130ef7a960`, via the existing repository source bundler. `catplay.tar.gz` SHA `fdf442cddc6a99711278c3c6f2d116ac035ad1ca7ae96f727f0d784bd360a570` (803 tracked files) and `catplay-g-iphone.tar.gz` SHA `304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812` (38 tracked files) were byte-reproducible across two runs. They remain ignored and private, not committed/uploaded. **Important:** metadata parse uses this recent clean engine source bundle; existing full-image workflow's old known-green engine checkout pin `121702b6` was **not modified** and no newer ARM target build is claimed.

**Reproducible commands (safe metadata, never launch a build task):**

```sh
cd /data/workspace/v851se-pinned-yocto-build-20261120
source ./activate-private-bitbake.sh
bitbake -p
bitbake -e v851s3-dtb > metadata-dtb-environment.txt
bitbake -e linux-sunxi > metadata-kernel-environment.txt
python3 /data/workspace/v851se-integration-morning-20261120/.ci/v851se-bitbake-metadata-contract.py \
  --dtb-env metadata-dtb-environment.txt \
  --kernel-env metadata-kernel-environment.txt \
  --report v851se-effective-metadata-report.json
```

**Observed:** `bitbake -p` **PASS**, parsed **1,772 `.bb` files**, 3,011 targets, 555 skipped, 1,415 masked, **zero parse errors**. Eleven nonfatal warnings include inherited unset flash offset helper lists, unusual Kconfig value notices and a meta-python pattern notice. These should not be misconstrued as a validated NAND layout or kernel Kconfig. Both `bitbake -e v851s3-dtb` and `bitbake -e linux-sunxi` **PASS** and give identical effective V851SE policy:

- `MACHINE="v851se-yunlian"`, `MACHINEOVERRIDES="v851:v851s:allwinner:armv7ve:v851se:v851se-yunlian"`.
- `C2A_APPEND="quiet"` and **`C2A_BOOTARGS="quiet"`**: the previous inherited `root=/dev/initrd` contradiction is **absent after real BitBake metadata expansion**, not merely in static source assertions.
- **`INITRAMFS_IMAGE=""`** (no FIT initrd), `PREFERRED_PROVIDER_virtual/kernel="linux-sunxi"` and effective kernel `LINUX_VERSION="7.2.13"`, source `SRCREV=3c172eede0d6b889ead876f45cc843070209208f`.
- No resolved `C2A_ROOTFS_OFFSET` assignment was found in those target environments. This is **not evidence of a usable external EROFS/UBI root device**. With no `root=`, the candidate remains **intentionally root-unmapped and not bootable** until the coordinator approves a source-backed root medium, partition layout and memory map.

Added `.ci/v851se-bitbake-metadata-contract.py`, a **text-only, fail-closed checker of actual effective `bitbake -e` output**, and four focused regression tests. It requires the exact machine and `armv7ve`, rootless `quiet`, empty initramfs, correct kernel provider/version; rejects `root=/dev/initrd`, an invented MTD root, unapproved flash offsets, incorrect provider/architecture or duplicate final variable assignment. Its private output explicitly says `rootfs_bootability_verified=false` and `flashable=false`. Raw `bitbake -e` dumps, locale, hosttools, ignored engine tarballs and private JSON stay outside Git. **This resolves the previously unverified BitBake metadata expansion only, not the actual compiled DTS `/chosen` or production FIT.**

## Additional current source and native host tests

- Complete current disposable firmware host/source fixture matrix: **504 test methods, 502 pass and two expected skips** (48 integration/metadata; 161 boot including actual native pinned 60-patch SPI-NAND C reader with ASan+UBSan and private nonbootable synthetic FIT; 46 kernel artifacts; 6 kernel configs; 23 gadget fixtures; 120 wireless pinned AIC+BusyBox source; 1 runtime source; 91 stock USB **offline**; 8 host CPP/DTC-compiled FDT tests). Config/kconfig/Rust metadata source preflights pass; Rust class checker still reports in-worktree OE-Core unavailable, despite the new *external private* pinned cache used for BitBake evaluation.
- Independently reproduced real CatPlay engine `490b7a9` native `catplay_c2a --lib --no-default-features`: **all 27 tests pass**, not only the two `runtime_` smoke cases, with runtime's cached isolated `libturbojpeg 3.1.3`, D-Bus/SSL and native Rust 1.100. Earlier 29 smaller engine BT/USB/MFi native tests passed at the same SHA; these are x86-64 host executables, **not ARM Yocto or on-device functionality**. The clone's two test-generated `test.h264`/`test.png` files were removed **only from integration's own temporary detached clone**, leaving peer worktrees untouched.

## Remaining target-build and release gates

- The coordinator **now owns allocation of the low-resource real target trial to the kernel worker only** (kernel branch `89c386e` notification). The private source and host tool cache is available for that worker to inspect/reuse safely; integration did **not** run `bitbake -c compile`, fetch whole Linux 7.2, build `virtual/kernel`, build U-Boot via a Yocto task, generate real `fitImage`, target Rust/CatPlay binaries or flash. Genuine ARM target Yocto still needs full pinned Linux source + patches, Clang/LLVM LTO toolchain, Rust/musl target sysroot, downloader/SSTATE availability and Kbuild modpost plus private outputs.
- Actual exact-HEAD raw kernel `Image`/`.config`/`System.map` and Linux memblock/CMA placement, production FIT payload sizes/embedded DTB/rootfs/64 MiB load/decompression, all **three AIC8800 + five gadget** `ELF32` modules with full vermagic and `Module.symvers`, actual `packages-split`/pkgdata, BusyBox `/sbin/ip` and `udhcpd` symlinks, generated AP and P2P regulatory country configs, valid EROFS/UBI mount/root and physical NAND geometry/recovery/MFi signer remain **unverified**. Older GitHub Actions are different-SHA historical evidence, not current CI. Do not set `root=/dev/mtdblockX`, import reference `country=US` or P2P `CN`, treat a 16 MiB requested CMA as actually placed, or publish opaque/full firmware.
- Stock USB **second one-shot trial** was launched by the separate owner; connector dropped during Wi-Fi handoff, so the run outcome and restore are **unknown** pending Windows-native private logs. Integration neither contacted Windows/USB hardware nor repeated or altered the experiment. The coordinator expressly says NO third trial.

**Readiness:** pinned Yocto **source/configuration/metadata parsing** and host test gates advanced significantly. **No actual exact-head target compile/image, real rootfs boot, RF, NAND recovery or release gate is passed.** Staging/port remains untouched pending review.

## 2026-11-20 ~17:18 AEDT — expanded production-layout metadata, beyond `quiet`

Rechecked coordinator `port/v851se-i2c@358eb3c` and current peer tips, with **no new integration target build**: kernel worker `work/v851se-kernel@4e53af5` already owns the low-resource single-thread Yocto trial. The native `perl-native 5.42` Errno header failure is **actually fixed privately** via `locincpth`; real task execution progressed to **181/291**, pausing during `openssl-native:do_compile` under worker's bounded limits, not because of a proven new compiler failure. No current `Image`, `System.map`, `Module.symvers`, AIC/gadget ELF or production FIT. Boot/wireless/runtime unchanged; stock USB worker continued independently to `686e065` with a single newly user-authorised Windows launcher submitted ~16:57 and **no recovered result yet**. Integration did not probe or run the laptop/USB experiment.

**New actual effective BitBake variables** were read from separate `bitbake -e` evaluation of all four V851SE recipes (source root, exact gitlinks and native private hosttools from the earlier section):

| Recipe | Effective result | Meaning, not a physical-storage claim |
|---|---|---|
| `c2a-initrd-image` | `IMAGE_FSTYPES="erofs-lz4hc tar.gz"` | Builds a standalone read-only EROFS payload; its `INITRAMFS_IMAGE=""` is not a promise that FIT embeds it |
| `c2a-system-image` | `IMAGE_FSTYPES="tar.gz ubi"`, `C2A_ROOTFS_FSTYPE="ubi"`, `UBI_VOLNAME="persist"` | Builds a *separate* UBI persistence volume; its name `persist` must not be mistaken for a kernel root filesystem map |
| `linux-yocto-fitimage` | `INITRAMFS_IMAGE=""`, `C2A_BOOTARGS="quiet"`, `FIT_HASH_ALG="crc32"` | Rootless FIT profile has no declared embedded ramdisk; CRC is not signed/authenticated boot |
| `c2a-system-bundle` | `C2A_USE_FITIMAGE="1"`, `C2A_WIC_INITRAMFS_EXT="erofs-lz4hc"` | Deploy bundle requires kernel FIT + separately generated EROFS file |

Crucially, actual `C2A_BUNDLE_ARTIFACTS` marks `v851se-yunlian.fitImage` and `v851se-yunlian.initrd.bin` **required (`1`)**, but machine `.c2aflash`, `.c2aota` and `.wic` artifacts **disabled (`0`)**; `C2A_FLASH_PARTITIONS`/`C2A_OTA_PARTITIONS` have no nonempty effective layout. Thus no coherent physical NAND placement, UBI-`ubiblock` mapping or bootable root device is defined. The source `fit-erofs-light.conf` comment offers `root=/dev/mtdblockX` as an example only, **not an observed target mount nor a safe default**. Correct choices depend on verified physical flash geometry/partition and kernel driver support, or a measured 64 MiB FIT-bundled alternative with real compressed/uncompressed kernel and EROFS sizes, boot-loader load addresses and Linux CMA allocation. There is no justification yet to invent an index, root args, loader offset or pretend a `persist` volume is the EROFS root.

Enhanced existing `.ci/v851se-bitbake-metadata-contract.py` to accept **all four optional `bitbake -e` environments together** and verify system `ubi` + `persist`, standalone `erofs-lz4hc`, no FIT ramdisk, valid FIT/source bundle flag `1`, and disabled `.c2aflash`/`.c2aota`/`.wic` flags `0`. Three new regression methods (bringing this tool's focused methods to **7**) reject a fabricated FIT ramdisk, UBI/root mismatch, unintended NAND flash layout and disabled EROFS bundle. No raw BitBake env, source archives or private binaries are committed. The actual new private JSON check passes and explicitly says `external_erofs_partition_map_verified=false`, `rootfs_bootability_verified=false`, `flashable=false`.

**Current disposable complete offline matrix: 507 methods, 505 PASS, 2 expected skips** (integration 51, boot 161, kernel artifact 46, kernel config 6, gadget 23, wireless 120, runtime 1, USB offline 91, compiled DTB 8). The separate true native C2A Rust host library 27/27 result from the earlier review remains valid; no new target/RF/hardware assertion. Worker kernel bootstrap and USB live experiments remain independently owned and were not copied into this snapshot. The exact-HEAD full Yocto + linked kernel/module ABI + production FIT + verified root mount and recovery/release gates remain CLOSED.
