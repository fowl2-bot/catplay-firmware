# V851SE RAM-only USB admission test harness (#991)

This crate carries the V851SE Yunlian Stage-N1 USB admission harness used on
the real dongle. It is offline-buildable and deliberately never runs against
NAND, `/mnt/*`, `/dev/mtd*`, or `/usr/bin/catplay_c2a` (RAM-only diagnostic
paths only).

## Host CLI

`v851se-usb-ram-test` talks to Stage-N1's CDC-ACM diagnostic serial console
(`/dev/ttyACM0`) using the `PING`/`STATUS`/`SH` protocol validated in
`src/lib.rs`:

```sh
cargo test --offline
cargo clippy --offline --all-targets -- -D warnings
cargo run --offline --bin v851se-usb-ram-test -- probe /dev/ttyACM0
```

The serial CLI still uses the target's existing Stage-N1 `SH` command for
one-off read-only probing. It does not upload or add shell scripts.

### Pinned jlap-build RAM-flasher launch

`v851se-usb-ram-test flasher-boot` is the pinned jlap-build RAM-only launch
procedure for the rebuilt Stage-N1 RAM flasher. It verifies the exact hashes
of the files actually staged on jlap-build before USB traffic:

- xfel v1.4.0 `bfd0b9ba...bd12`
- helper SPL `7555b3b7...ae0d` (49,152 B)
- U-Boot proper `7cde14ea...63f1` (221,432 B, rev/4 build with direct MTD bad-block read fix, ECC/short-read/isbad hardening, and EUCLEAN retlen/ret reset)
- RAM-flasher FIT `944b31ef...def4` (8,607,148 B, from exact-head
  `tools/v851se-nand-bringup/nand-image/nand_init.c` with
  `-DCATPLAY_RAM_FLASHER=1`)

It generates volatile uEnv/header files, uploads helper SPL, uEnv, synthetic
FEL header, flasher FIT at `0x41000000`, and proper at `0x42000000`, verifies
every readback hash, checks the CPRAMv01 handoff, then executes proper once.
The uEnv overrides `bootcmd` with `bootm 0x41000000` so U-Boot does not execute
`catplay_ab_boot` or read NAND. The flasher PID 1 feeds `/dev/watchdog0` while
healthy but leaves RTC GP2 armed; cleanup sends `REBOOT_FEL` and `xfel reset`
returns installed Stage-N1 without any NAND write.

```sh
v851se-usb-ram-test flasher-boot \
  /home/fowl/cedrus-835-compile/xfel-pinned/xfel \
  <artifact>/flasher/helper-spl.bin \
  <artifact>/proof/u-boot-proper.bin \
  <artifact>/flasher/stage-n1-ram-flasher.fit \
  <evidence-dir>
```

## RAM-backed persist MTD normal-path variant (test-only)

`phram-dtb`, `phram-fit`, and `phram-boot` drive the test-only normal-path
variant without a shell helper:

- `phram-dtb <dtc-bin> <product-dtb> <out-dtb>` decompiles the candidate DTB,
  disables `/soc/spi@4025000`, adds a `no-map` `/reserved-memory` node for
  `0x40c40000..0x41800000` (94 x 128 KiB PEBs), updates `/chosen/bootargs`
  with `phram.phram=persist,0x40c40000,0xbc0000,0x20000`, and recompiles it.
- `phram-fit <mkimage-bin> <test-kernel> <product-dtb> <product-erofs> <out-fit>`
  assembles a test FIT using the test kernel and the unmodified production DTB
  and EROFS ramdisk.
- `phram-boot <xfel-bin> <helper-spl> <proper> <fit> <persist-ubi> <test-dtb> <out-dir>`
  uploads the FIT at `0x42100000`, the padded (`0xFF` tail) `persist.ubi` at
  `0x40c40000`, U-Boot proper at `0x42000000`, uEnv at `0x41a00000`, and the
  test DTB at `0x41900000`, verifying every readback SHA-256, then executes
  U-Boot proper once. The uEnv boots with the normal product cmdline plus
  `phram.phram=persist,0x40c40000,0xbc0000,0x20000` (no `c2a_no_ovl`). The
  FIT starts at `0x42100000` above U-Boot proper+BSS and must end at or below
  `0x43000000`: U-Boot's `CONFIG_PRE_CON_BUF_ADDR=0x4f000000` aliases to
  `0x43000000` on 64 MiB DRAM, so early pre-console writes would corrupt a FIT
  spanning that address (the tool rejects such layouts). The FIT stays below
  the FIT FDT load address (`0x43200000`); the PHRAM region sits above the ARM zImage
  decompression/self-relocation footprint (`~0x40008000..~0x40bf4000`), and
  `initrd_high`/`fdt_high` are raised to `0x43c00000` so the initrd and FDT
  relocate above the FIT just below the relocated-U-Boot reserve.

The kernel side is enabled only by passing `CATPLAY_TEST_PHRAM=1` through
BitBake environment passthrough in an isolated test build. The committed
fragment `meta-sunxi/recipes-kernel/linux-sunxi/test-phram/test-phram.cfg`
sets `CONFIG_MTD_PHRAM=y`; the adjacent test-only geometry patch gives PHRAM
the 2048-byte page write size expected by the production `persist.ubi`
layout. Both are outside `files/` and are not referenced when the override is
off, so production builds keep the exact candidate task hashes and artifacts.

## Device-side Rust binaries

The original `device-scripts/` shell scripts and C `insmod_params` helper were
ported to compile-time-checked Rust in this crate:

- `insmod_params` replaces `device-scripts/insmod_params.c`; it invokes
  `init_module(2)` directly with module parameters because Stage-N1's BusyBox
  `insmod` ignores parameters.
- `test-recovery-gadget` replaces `device-scripts/test-recovery-gadget.sh`
  (b1 recovery NCM path, Rust `TcpListener` greeting on `:19999`, logs
  `/tmp/test_b1.log`).
- `test-g-iphone` replaces `device-scripts/test-g-iphone.sh` (a `g_iphone.ko`
  admission plus b2 recovery NCM path, Rust `TcpListener` greeting on `:19998`,
  logs `/tmp/test_a.log`).
- `test-production-recovery` is the production-path proof entry point: after
  arming the reboot guard it unbinds Stage-N1 `catplay_diag`, calls the real
  public `RecoveryGadget::start_with_admission(...SystemRecoveryUsbActions)`
  (explicit allowed only in this test binary, not a production gate), verifies
  the bound gadget/ifname, waits on `192.168.51.2:19996` for a host DHCP/TCP
  check, then tears down and restores `catplay_diag`. Intended to run inside a
  chroot of the new rootfs archive on tmpfs with `/sys`, `/proc` and `/dev`
  bound; logs `/tmp/test_production_recovery.log`. Never run on NAND/persist.

### Self-armed reboot safety net

All three device test binaries unbind Stage-N1 `catplay_diag`, which drops
`/dev/ttyACM0`. Before any such USB/role mutation they self-arm a detached
timed-reboot guard by re-executing themselves in the hidden `--reboot-guard`
mode (no shell script or extra helper binary):

1. The guard child runs in its own session (`setsid`, with no controlling
   tty) and ignores `SIGHUP`/`SIGPIPE`, so tty hangup, closed-pipe writes, or
   parent/session-leader exit cannot kill it before its deadline. It atomically
   creates `/tmp/<b1|a>-reboot.pid` with its own PID, then signals `ARMED`
   over a pipe.
2. The parent verifies both the handshake and that the marker contains the
   child's exact PID. If the marker already exists, spawning fails, or the
   handshake/marker does not match, the parent refuses to continue **before**
   unbinding `catplay_diag`. Failure cleanup only removes a marker whose PID
   matches the failed child, never another guard's marker.
3. If the test crashes, hangs, or fails after arming, the guard stays alive
   and invokes Linux `reboot(2)` (`LINUX_REBOOT_CMD_RESTART`) after
   **120 seconds**, restoring Stage-N1 diagnostic USB.
4. On normal completion, the guard is cancelled (child killed, marker removed)
   only after `catplay_diag` was successfully rebound, every `usb0` restore
   `ip` command (`addr flush`, `addr add 10.42.0.2/24`, `link set up`)
   returned 0, and `ip addr/link show dev usb0` readback confirms the address
   and `UP` flag. A failed restore leaves the guard armed.

Do not pre-create the marker from the host; a stale `/tmp/<prefix>-reboot.pid`
makes the binary fail closed until removed or the device reboots. Invalid NCM
`ifname` reads fail fast without falling back to `usb0`.

### RecoveryGadget scope and `/usr/sbin/udhcpd`

Production `RecoveryGadget` (`meta-carlinkit/recipes-bsp/carlinkit-otalib`)
requires `/usr/sbin/udhcpd`. It now checks that path before any modprobe,
configfs cleanup, gadget creation, or network mutation and returns
`Failed("udhcpd missing")` without touching USB.

- Target Yocto rootfs scope: pinned `openembedded-core` `5d1aa5c` BusyBox
  `meta/recipes-core/busybox/busybox/defconfig` sets `CONFIG_UDHCPD=y`
  (and `CONFIG_IP=y`, IPv4 link/address, IPv6), `busybox_%.bbappend` uses that
  defconfig plus `busybox-more.cfg`, and `busybox-more.cfg` now explicitly
  sets `CONFIG_UDHCPD=y`. `tools/v851se-wireless/check_radio_applets.py`
  verifies the actual built rootfs `/usr/sbin/udhcpd` executable when run on
  an image. Effective target rootfs/deployment and live DHCP/SSH remain
  unverified here.
- Stage-N1 BusyBox has no `udhcpd`; these RAM test binaries intentionally
  bypass it with a Rust `TcpListener`. RecoveryGadget is therefore
  target-Yocto-only and cannot reach `Verified` on Stage-N1. On any image
  lacking `udhcpd` it now fails before mutating USB instead of leaving a
  configured NCM gadget behind.

### Configfs cleanup

Cleanup unbinds `UDC`, unlinks configuration symlinks, and rmdirs only
user-created directories deepest-first. It never attempts `rmdir` on configfs
default groups (`configs/c.1/strings`, gadget `strings`, `functions`), which
reject removal with `EPERM` and vanish with their parent. Cleanup propagates
the first real unbind/umount/unlink/rmdir failure only after best-effort
teardown, tolerating only ENOENT and privileged not-mounted `EINVAL`, and
`start_allowed` stops before creating a new gadget on failure.

Build the ARMv7 static device binaries for upload to Stage-N1 (`/tmp/mods`):

```sh
cargo build --release --offline --target armv7-unknown-linux-musleabihf \
  --bin insmod_params --bin test-recovery-gadget --bin test-g-iphone \
  --bin test-production-recovery
```

This requires the `armv7-unknown-linux-musleabihf` Rust std target and a
static ARM musl linker. When using a `zig cc` linker wrapper, pass
`-C link-self-contained=no` in `RUSTFLAGS` to avoid duplicate CRT objects.

Do not commit built binaries, module `.ko` files, keys, or private firmware.
