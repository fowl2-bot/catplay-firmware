# ISSUE-173: actual host-built V851SE RAM-only diagnostic FIT

**2026-11-24 AEDT. Host-only L1 artifact; NOT a device-booted, signed, flashable, or ROM-recovery-verified firmware.** ISSUE-5, L2 hardware and L3 physical trials remain blocked. No USB, MTD, NAND, xfel, RTC, watchdog or network operations performed.

## Reproduce

From the integration worktree, run:
- python3 tools/v851se-ram-diag/build.py
- python3 -m unittest discover -s .ci/tests -p test_v851se_ram_diag_fit.py -v
- python3 .ci/boot/check-v851se-fit.py --fit build/issue173-private/diag.fit --resolved-config /data/workspace/v851se-boot-local-toolchain/build/v851-main/.config --libfdt /data/workspace/v851se-boot-local-toolchain/extract/usr/lib/x86_64-linux-gnu/libfdt.so.1

Only integration-owned ignored scratch build/issue173-private (0700) is written; private output ceiling 512 MiB, actual ~17 MiB. Builder pins the genuine reviewed original Linux kernel Image, board DTB, original GCC/cc1, U-Boot dtc and mkimage by SHA256. No source/tool downloads or heavy Yocto rebuild.

The real GNU ARM cross-compiler produces /init: static ELF32 little-endian ARM ET_EXEC EABI, no interpreter, no glibc, no shell. PID1 only prints diagnostic markers, attempts to mount volatile proc, sysfs, devtmpfs and loops on nanosleep; it never touches persistent NAND, USB, RTC, watchdog, or firmware update functions. An actual console is unproven. Deterministic gzip+newc includes exactly root, /dev, /proc, /sys, virtual character /dev/console (5:1), executable /init. The builder independently checks newc entries, paths, modes, gzip decompression and identity with ARM ELF. Linux Kconfig confirms BLK_DEV_INITRD, RD_GZIP, BINFMT_ELF, DEVTMPFS, PROC_FS and SYSFS support.

Real U-Boot mkimage -f created diag.fit with genuine pinned Linux Image, actual dtc-produced board DTB adding /chosen/bootargs=rdinit=/init, and gzip newc initrd. FIT default conf-1 references all three exact payloads; native libfdt checker validates three real CRC32 hashes, actual bytes, load addresses and 64MiB bounds. **CRC32 is NOT a cryptographic signature:** current SPL supports CONFIG_SPL_CRC32 but disables CONFIG_SPL_SHA256. Separate recorded SHA256 provides host provenance only, not trusted boot.

## Actual evidence

| Artifact | Bytes | SHA256 |
| --- | ---: | --- |
| Existing kernel Image (7.2.13-c2a) | 8,381,348 | 03c4c638a12b8cc629a5fdb6fb933e957816facd67fbc6f451437af6a2f99668 |
| Existing genuine owner V851SE board DTB | 32,367 | 454801f9ae4bb5eee6e2166cca2aa134d2c9339589b867f488770bf1dd45b544 |
| New static ARM /init | 1,436 | 0070413843c8675b7b5482a07d7029a0043096c9c2b43dfe8032a988338ad33c |
| New expanded newc (6 entries) | 2,260 | private evidence |
| New gzip newc | 888 | private evidence |
| New board DTB with rdinit=/init | 20,004 | private evidence |
| **Actual 3-payload FIT** | **8,403,708** | **dcf0339a83f0ebf4f0337e76b10af13a3726279c1cf05b32bc44e23145785cff** |

The second full real rebuild matched these bytes and SHA256. Only source, validator and provenance are tracked; all binaries and full FIT remain private.

## Phase-aware DRAM model (64 MiB 0x40000000–0x44000000, CMA requested 16 MiB unplaced)

| Role | Start–end exclusive | Real state |
| --- | --- | --- |
| Linux uncompressed Image | 0x40008000–0x408063a4 | Actual 8,381,348 bytes, target execution unverified |
| FIT input staging | 0x41000000–0x41803afc | Actual FIT fits modeled 16MiB staging |
| Main U-Boot text base / SPL FIT fallback | 0x42000000–0x42803afc | **Unresolved risk:** 8.4MiB fallback header buffer begins at U-Boot text base; lifetime/allocator not proven |
| gzip initramfs input | 0x42a00000–0x42a00378 | 888 bytes; expanded 2,260-byte newc allocation at Linux runtime unknown |
| Board FDT | 0x43000000–0x43004e24 | Actual 20,004 bytes; **overlaps hypothetical** top16MiB CMA, actual base unknown |
| SPL malloc candidate | 0x43b00000–0x43c00000 | Source-constrained 1MiB, runtime use unproven |
| SPL BSS candidate | 0x43e00000–0x43e80000 | Source-constrained, exact stack extent unproven |

The actual existing check-v851se-fit.py validates hard non-overlap, 64MiB limits, FIT hashes, configuration references, BSS, stack pointer and SPL malloc candidate. New independent tests reject wrong ELF/architecture/interpreter, corrupt/truncated cpio, truncated FIT, wrong root metadata, and FIT ramdisk inside staged-input memory. **Neither this model nor a passing host checker proves kernel/U-Boot phase transition safety, actual CMA placement, SPL FIT heap fallback, ROM FEL access, or target bootability.**

## Recovery STOP gates and next owner

- Kernel/boot owners: review live SPL/U-Boot FIT loader buffer lifetime (especially main U-Boot text overlap), stack and true Linux CMA placement; actual exact-source bootloader and RAM-only rdinit load/entry must be established before hardware execution.
- FEL/USB owners: L2 passive observation, already-in-ROM read-only identity, and state-changing volatile DDR/RAM execution are DIFFERENT operations requiring separate approval. Exact sealed-device BootROM USB FEL and Boot0-independent unbrick route remain unverified.
- SPI-NAND: independent reviewed ISSUE167/168 proves default xfel spinand_detect/read sends NAND reset and may clear 0xA0 protection, omits OOB/BBT and lacks complete transfer/ECC verification. Default xfel main-page read is **neither passive nor a raw restorable backup**. No MTD0 write is permitted.
- Correct volatile loading requires vetted FEL SPL/main U-Boot selection; staging SPL and staging-proper SPL force SPI-NAND and cannot be treated as pure DRAM loaders. No flash trial or runtime watchdog/RTC actuation is authorised by ISSUE173.

**Acceptance:** Genuine reproducible offline ARM static PID1, deterministic gzip newc, FIT with real pinned kernel/DTB/ramdisk and validated integrity/range evidence. Remaining live recovery and physical boot gates explicitly CLOSED.

## Independent review correction — direct SPL Linux initrd handoff is absent

The kernel reviewer independently verified the retained FIT and ARM ELF, then identified a **concrete source-level blocker**, not merely an unmeasured runtime uncertainty. The exact resolved v851-main build uses CONFIG_SPL_LOAD_FIT=y and CONFIG_SPL_OS_BOOT=y with SPL_LOAD_FIT_FULL and SPL_OS_BOOT_ARGS disabled. Its pinned source common/spl/spl_fit.c selects kernel, FDT and loadables, but never resolves FIT_RAMDISK_PROP or loads this FIT's ramdisk by that reference. The Linux branch in common/spl/spl.c fixes up the FDT and passes it as the argument; arch/arm/lib/spl.c then calls the ARM32 kernel entry with that FDT. The actual embedded board FDT contains rdinit=/init but lacks both linux,initrd-start and linux,initrd-end.

**Direct simple-FIT SPL-to-Linux boot therefore does not deliver the external diagnostic initramfs.** The valid FIT ramdisk reference and load-address metadata are packaging evidence, not proof of a working RAM diagnostic. The prior PASS is restricted to host artifact integrity and modeled placement; it must not be interpreted as acceptance of a boot path. The prior private proof.json is a historical packaging report. No binary has been rebuilt or changed for this correction.

The new read-only command "python3 tools/v851se-ram-diag/build.py --audit-handoff" reads the exact retained FIT, embedded DTB, resolved SPL configuration, and SHA-pinned original three U-Boot source files. It returns BLOCKED_DIRECT_SPL_INITRD_HANDOFF_ABSENT and explicit false delivery/boot flags. Future builds include this report; source/config drift fails closed pending review. Four focused negative/read-only tests verify the distinction using the actual FIT, not a fixture.

A separate boot-owner change must establish a real ramdisk delivery path: either an explicitly reviewed SPL loader with verified initrd address fixups, or a verified U-Boot-proper bootm path. Both require phase-safe addresses, correct FDT handoff, and separate device authorisation. Do not simply add initrd address properties without proving loading and lifetime. The SPL fallback buffer and CMA risks remain open. ISSUE5, L2 and L3 remain closed.
