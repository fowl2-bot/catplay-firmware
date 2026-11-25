# L3 RAM-only USB CDC-ACM Observable Diagnostic FIT (Zero-NAND)

**Date:** 2026-11-25 (AEDT) | **Scope:** Offline host build and verification only. No live device access, FEL entry, or flashing.

## Purpose

`ISSUE-173` / `ISSUE-176` produced a non-interactive static `/init` that prints only to stdout/UART0 (which requires opening the sealed dongle enclosure). To make our first L3 volatile DRAM boot of `Linux 7.2.13-c2a` directly observable and interactive over the dongle's external USB Type-C/A port without touching SPI-NAND:

1. **`tools/v851se-ram-diag/usb_diag_init.c`**: Freestanding static ARM32 EABI PID 1 (`_start`) that:
   - Mounts `proc`, `sysfs`, `devtmpfs`, and `configfs` (`/sys/kernel/config`).
   - Polls `/sys/class/udc` and configures a Linux USB ConfigFS CDC-ACM gadget (`0x1d6b:0x0104`, `"V851SE RAM Diag 7.2.13-c2a"`, `functions/acm.usb0`).
   - Opens `/dev/ttyGS0` and emits a structured banner + 1 Hz heartbeat, plus handles bounded read-only ASCII commands (`PING`, `STATUS`, `MEM`, `BUS`, `DMESG`) covering `/proc/version`, `/proc/uptime`, `/proc/meminfo`, `/sys/class/udc`, `/sys/bus/{mmc,sdio,i2c}/devices`, and bounded `/dev/kmsg`.
   - Contains zero references to `/dev/mtd`, `/dev/spidev`, `/dev/mem`, `sunxi_dump`, or RTC addresses (enforced by static binary check).
2. **`tools/v851se-ram-diag/build_usb_diag_fit.py`**:
   - Verifies compiled `Linux 7.2.13-c2a` kernel `.config` includes `CONFIG_CONFIGFS_FS=y`, `CONFIG_USB_CONFIGFS=y`, `CONFIG_USB_CONFIGFS_ACM=y`, `CONFIG_USB_F_ACM=y`, and `CONFIG_USB_MUSB_SUNXI=y`.
   - Derives `board-ram-only-usb-diag.dtb` from the pinned V851SE DTB with `/chosen/bootargs = "rdinit=/init"` and **`/soc/spi@4025000` (`spi0`) set to `status = "disabled"`** (preventing Linux `spinand_init()` from issuing `BL_ALL_UNLOCKED` to the soldered SPI-NAND during L3 RAM trials), while preserving `/soc/usb@4100000` (`status = "okay"`, `dr_mode = "peripheral"`).
   - Packages external-data `usb-diag.fit` (for pairing with the `ISSUE-176` `v851-fel` SPL + RAM-only `v851-main` proper pair) under private scratch `build/issue-usb-diag-private/`, verifies pairwise 64 MiB DRAM non-overlap against the `0x40f00000..0x40f00080` handoff record, and exercises the compiled native U-Boot `boot_ramdisk_high` + `fdt_initrd` relocation path against the built payloads.
3. **`tools/v851se-ram-diag/test_usb_diag_fit.py`**:
   - Compiles `usb_diag_init.c` with `-DHOST_TEST` and runs it against a mock sysfs/procfs/configfs root + PTY `/dev/ttyGS0`, verifying ConfigFS layout, UDC binding, `PING`/`STATUS`/`MEM`/`BUS`/`DMESG` replies, graceful missing-UDC behavior, negative DTS/ELF guards, and full FIT/handoff verification.

## Limits

- Offline host build and mocked/native U-Boot shim proof only (`ram_boot_verified=false`).
- Real hardware boot awaits `v851se-stock-usb-debug` completing L2 FEL entry (`1f3a:efe8`), ROM ID, return-to-stock, and a protection-preserving raw SPI-NAND backup under `ISSUE-194` / `ISSUE-167`.

## Review fixes — ISSUE273

Fail closed before binding: checked all virtual mounts, require a unique bounded
UDC name, fresh gadget, required ConfigFS directories, exact single-transaction
attribute writes, function/config link and final UDC bind. Kernel-generated
container directories are mocked only on host; an existing gadget is untouched.
Failed final bind attempts best-effort unbind of the newly owned gadget; no ready
banner on setup failure. Actual ConfigFS mount and binding remain target gates.

Raw tty mode is explicitly configured (ARM UAPI layout verified against the
pinned kernel headers); stream writes handle short writes and bounded EINTR/EAGAIN
retries, abandon failed output and reopen with a line boundary. All literal
writes use exact lengths. Reject embedded NUL, non-printable and overlong input
lines rather than treating a truncated prefix as a command. Host tests exercise
fragmented commands, injected three-byte writes and EAGAIN, raw PTY, malformed
lines and recovery, short ConfigFS attribute, preexisting gadget, ambiguous
UDC and missing ConfigFS. Full host/FIT suite passed with actual ARM PID1
rebuild and native relocation tests.

Final rebuilt private FIT 8407336 B SHA256
4c84ddff750338b5e8e82114327de055ecded142bae8deffc79105446fe1c883;
init ELF 10036 B SHA256
d7e6031507e94e1a3f11608a7dd71f708aafcc7582d2c9baf6361bc719f6d9dd.
DTB unchanged 81974843c75c03e54b1e082ecf11a918df873f4fc8aca4392240d79d19515e8f.
Host-only; no physical RAM boot, enumeration, hardware authorization or
proof of actual NAND protection. No hardware operation.
