# V851SE boot/recovery — final specialist handoff (2026-11-21 AEDT)

**Owner:** boot stream `work/v851se-boot`, Git remote `dawnha` (`/data/workspace/git-remotes/catplay-firmware.git`).
**State:** source/host work complete; **ready for integration ownership / dormant specialist**, subject to coordinator/user consolidation decision. Do not auto-merge or delete this branch. Only the boot worker should append to it until an explicit ownership change. This file is **not** a firmware release approval.

## Proven, repeatable acceptance

- Pinned U-Boot upstream base `u-boot/u-boot@3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7`. Exact recipe series **60/60 quilt patches apply fuzz=0**. Source-config Kconfig check passes, `MMC_SUNXI_HAS_NEW_MODE` is conditional on MMC being enabled, selected V851SE main `.config` contract passes. No arbitrary physical NAND geometry or ID values were widened.
- **Real GNU ARM GCC 12.2.0 cross-link, not Yocto target compile:** main `u-boot.bin` **212,192 B**; main SPL eGON **57,344 B**; FEL SPL **57,344 B**; staging SPL **57,344 B**; staging proper U-Boot **212,232 B**. Four independently generated resolved `.config` files. Five real ARM ELF checks and three eGON additive checksum/address/SRAM checks pass. Main SPL **64 KiB** headroom, FEL/staging **40 KiB** each. These are *local linked source binaries*, not booted silicon or necessarily current merged Yocto artifacts.
- **161/161 host tests PASS with explicitly supplied optional test tools/fixtures, zero skips on the verified DawnHA host** (2026-11-21). Suite covers FIT libfdt/CRC32/hash/description/config references; decoded gzip bounded to configured 16 MiB and explicit load ranges; 64 MiB DRAM, temporary FIT stage and SRAM/heap/BSS guard; eGON/ELF/DTB; inconsistent `root=/dev/initrd` with missing FIT ramdisk; generated FIT default FDT matching the independently compiled board DTB, including compressed FDT and external-data FIT; negative integrity/file-absence cases.
- **Actual native C source executed:** `.ci/boot/test_spinand_native.py` builds pinned `drivers/mtd/nand/spi/spl.c` and its real public header against mock read-only NAND commands. **14 fake-NAND C cases pass**, also under AddressSanitizer and UndefinedBehaviorSanitizer. Logical bad-block mapping, ECC off for raw marker / on for data, uncorrectable ECC, transport faults, bounds and state restoration covered. This is *not* proof of actual chip identity/ECC interpretation, OOB format, BootROM boot scan or recovery. Host GCC emits `-Wmaybe-uninitialized` on benchmark-only timer fields at `-O2`; the native harness exempts **only this warning** from `-Werror`. Genuine ARM source compilation has no such warning.
- Private, **nonbootable** synthetic `mkimage` FITs containing the genuinely compiled open U-Boot+board DTB (embedded/external, raw/gzip FDT) passed the complete offline checker. An additional FIT bundling the real *older* Yocto DTB with `root=/dev/initrd` and no ramdisk passes hashes but correctly **fails** the boot-chain rootfs contract. These files reside only in separate DawnHA scratch outside Git and are **not** the unknown actual production FIT.

## Exact local reproduction (boot-only)

```sh
# In the owned source tree, with separately provisioned pinned/60-patch
# U-Boot checkout, native GCC, native libfdt + real pinned mkimage, and
# the opt-in locally compiled open-component FIT/DTB fixtures:
V851SE_UBOOT_TREE=/data/workspace/v851se-boot-local-compile \
V851SE_HOST_CC=/data/workspace/v851se-boot-local-toolchain/bin/gcc \
V851SE_SANITIZERS=1 \
V851SE_COMPONENT_BUILD_ROOT=/data/workspace/v851se-boot-local-toolchain/build \
V851SE_COMPONENT_FIT=/data/workspace/v851se-boot-local-toolchain/fit-real-open-components-probe/open-only.itb \
V851SE_COMPONENT_FIT_GZIP=/data/workspace/v851se-boot-local-toolchain/fit-real-open-components-probe/open-only-gzip-dtb.itb \
V851SE_COMPONENT_FIT_EXTERNAL=/data/workspace/v851se-boot-local-toolchain/fit-real-open-components-probe/open-only-external.itb \
V851SE_COMPONENT_DTB=/data/workspace/v851se-six-stream-local-artifacts-20261119/v851se-yunlian.dtb \
V851SE_READELF=/data/workspace/v851se-boot-local-toolchain/extract/usr/bin/arm-linux-gnueabihf-readelf \
V851SE_LIBFDT=/data/workspace/v851se-boot-bin/libfdt/usr/lib/x86_64-linux-gnu/libfdt.so.1 \
V851SE_MKIMAGE=/data/workspace/v851se-boot-local-toolchain/build/v851-main/tools/mkimage \
V851SE_LEGACY_NO_RAMDISK_FIT=/data/workspace/v851se-boot-local-toolchain/fit-legacy-bootargs-probe/legacy-mismatch.itb \
V851SE_LEGACY_YOCTO_DTB=/data/workspace/v851se-boot-baseline-open-artifacts-20261119/v851se-yunlian.dtb \
python3 -m unittest discover -s .ci/boot -p 'test_*.py' -q

python3 .ci/boot/check-v851se-patchstack.py \
  --source /data/workspace/v851se-boot-upstream-uboot \
  --patch-tool /data/workspace/v851se-boot-bin/usr/bin/patch --json
```

Toolchain/PATH/LD_LIBRARY_PATH on DawnHA may require the isolated `v851se-boot-local-toolchain/{bin,extract/usr/bin}` and its `extract/usr/lib/x86_64-linux-gnu` loader path (see `docs/V851SE-BOOT-CONTRACT.md`). If an optional fixture/library/compiler is absent, tests deliberately **skip**; never report skipped tests as executed. Neither the local build source checkout nor binary fixtures are stored in Git.

## Integration owns the next genuinely useful steps

1. **Actual reviewed same-head Yocto build:** Review the boot source and native harness commits on this worker branch, preserving old commits. In an **integration-owned disposable** merged source snapshot, run the pinned supported `bitbake virtual/bootloader` with actual OE-Core/Clang and target machine; preserve the four resolved V851SE `.config` files, five linked ELF/eGON outputs and local provenance. Run source/config checks, ELF/SRAM/eGON validators, compare with the GCC build. Kernel stream separately owns the expensive **single-job** LLVM/Linux 7.2.13 target build. Do not start a competing kernel build, publish complete binary outputs or promote staging without explicit coordinator approval.
2. **Actual private production FIT + kernel/memory:** Run `.ci/boot/check-v851se-generated.py --build-root /private/actual-uboot-B --fit /private/production/fitImage --dtb /private/actual-v851se-yunlian.dtb --readelf /private/target-readelf --libfdt /private/libfdt.so.1`. The checker requires genuine image bytes, validates all referenced FIT configurations/hash/data placements and exact default FDT, returns **text only** with categorized load ranges and memory/bootargs unknown flags. Produce the actual kernel *uncompressed* `Image`, matching `System.map`, resolved `.config`, genuine device tree, and measured selected FIT load/compression ranges; kernel owner correlates dynamic 16 MiB CMA and fixed `/memreserve/`/reserved-memory at **64 MiB DRAM**. The historical text-only 3,733,855 B FIT report cannot establish embedded/external data layout, actual hash validity or rootfs status.
3. **Rootfs architecture decision:** Selected `fit-erofs-light.conf` disables FIT ramdisk; old Yocto DTB demanded `root=/dev/initrd`, contradictory if no runtime override. Actual pinned BitBake metadata now confirms a **separate EROFS**, separate UBI persist, ramdisk-free FIT and provisional V851SE rootless `quiet` bootargs, but **no verified root medium/mountable NAND partition mapping**. Integration must prove the actual external root medium and effective kernel root args, or deliberately choose a size-validated FIT ramdisk design. Do **not** fabricate an MTD index or call `quiet` bootable. The generated chain checker fails when a compiled DTB requires `/dev/initrd` without default FIT ramdisk; absent root args are marked **unknown**, not accepted as a ready-to-boot rootfs.
4. **Physical recovery remains separate approval/work:** Verify actual NAND manufacturer/device/third ID byte, page and spare/OOB geometry, ECC/status bit contract, bad-block mapping, vendor Boot0/Boot1 scan and actual BootROM FEL; validate an independently restorable full stock backup **before** contemplating writes. A FEL-linked SPL is **not** proof of BootROM FEL access. No NAND/MTD/OOB reads/writes, flash, persistent firmware change, stock dump publication or release is approved by this handoff. This stream never accessed the dongle.

## Resume boot specialist ONLY for a concrete trigger

- Exact-target Yocto/U-Boot compiler, linker, config/patch or image generation failure with logs and same-head SHA.
- A failing private production FIT/ELF/SRAM/CRC/FDT/64MiB check that can be reproduced from redacted metadata or locally permitted input.
- Verified physical NAND ID/ECC/OOB/BootROM evidence requiring **source-backed**, separately authorised changes to the read-only recovery/loader contract.
- Coordinator/user explicitly opts to continue independent boot development rather than adopt the five-owner consolidation.

Integration can consume all existing `.ci/boot/` acceptance tests and documentation without this specialist running periodically. The coordinator's `COORDINATOR-STREAM-CONSOLIDATION-2026-11-21.md` remains a **proposal** until user/coordination approval. This handoff preserves ownership boundaries and does not itself merge, freeze/delete branches, touch staging or schedule any work.
