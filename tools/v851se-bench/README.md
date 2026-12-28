# v851se-bench and v851se-userspace-bench

Rust host tools for the #991 V851SE offline preparation and bounded
userspace-on-Stage-N1 checks. Run all cargo commands from this directory
(`tools/v851se-bench`).

## Threat model: trusted code, NOT a sandbox

`v851se-userspace-bench` runs our own pinned/reviewed Linux userspace
(`catplay_c2a` and `/etc/init.d/catplay`) inside a chroot on the already-running
Stage-N1 `7.2.13-c2a` system. **This is trusted-code execution in a chroot, not
containment or a sandbox.** The payload runs as root in the initial user
namespace with full capabilities; mount namespaces/seccomp are not enabled by
the Stage-N1 kernel, `/proc` exposes host PIDs, and a root process could still
reach host paths or call mount/mknod. Do not use this runner for untrusted code.

We deliberately did not add a privilege drop: the staged image's `bin/busybox`
is setuid-root and its `chroot`/init/start-stop-daemon path provides no clean
unprivileged execution boundary without extra machinery. The safety of this
run therefore comes from pinned inputs, review of the exact binary/config, and
the fail-closed checks below, not from isolation.

The runner never enters FEL/xfel, performs no flash/NAND/MTD/UBI or `/persist`
access, never loads modules, does not write gadget/UDC/role-switch, and does not
run `c2a-overlay-init`, `carlinkit-init`/`carlinkit_otalib`, D-Bus identity,
Dropbear, Bluetooth, hostapd/wpa_supplicant or radio services.

## Device-side deadman and cleanup

- **Armed before staging:** `ArmDeadman` starts a `setsid`-detached shell loop
  with `</dev/null >/dev/null 2>&1` before the tmpfs is mounted. It reads a
  monotonically renewed token file; after ~75 s without a renew it fires. It
  survives hangup of the serial/control session and keeps running if the host
  dies or serial disappears.
- **Stays armed until mount-gone is confirmed:** renewals happen between stages
  and during sampling. The host sends `DisarmDeadman` only after device unmount
  reports `CLEAN_MOUNT_GONE` and the post-cleanup read-only gate confirms
  `root_mounts=0`. If cleanup/unmount fails, the host exits 90 and leaves the
  deadman armed so it finishes cleanup.
- **What the deadman does on fire:** kills all background receiver processes
  marked `C2A_RECV=...` (`nc`/`gunzip`/`tar`/`timeout`), kills all processes
  whose `/proc/<pid>/root` is `/mnt/c2a-root`, then retries unmounting
  `/mnt/c2a-root/{proc,sys,dev}` and `/mnt/c2a-root` for up to 10 s while
  re-killing stragglers. Only if the mount still remains after those retries
  does it use its last-resort `busybox reboot` fallback (a reboot returns to
  NAND Stage-N1).
- **Normal/failure cleanup:** on every exit path (success, error, panic, signal)
  the host kills receivers by `C2A_RECV` marker and chroot processes, sends
  `KillReceivers`/`KillChroot`, polls `CheckProcessesGone` until both are gone,
  retries `UnmountRootfs` (device also polls/retries) with a second host cycle
  if needed, restores host NCM, re-runs the read-only gate + STATUS, and only
  then disarms the deadman. Any cleanup/Stage-N1 mismatch returns exit 90.

## Fail-closed pre-start checks

- **Per-stage receiver status:** the rootfs stream uses explicit
  `nc`/`gunzip`/`tar` wrapper status files (`nc.rc`, `gz.rc`, `tar.rc`) instead
  of relying on the last pipeline stage (BusyBox ash has no `pipefail`), so a
  gzip CRC error or receiver failure cannot be masked by `tar`.
- **On-device base/executable hashes:** before overlay/start, the runner checks
  base files plus `/etc/init.d/catplay`, `/etc/init.d/functions`,
  `libdbus-1.so.3`, `libunwind.so.1` and the musl loader symlink against pinned
  SHA-256 values, then checks the final overlay hashes.
- **Config/I2C gate:** after writing `catplay.conf`, `VerifyConfig` checks its
  exact SHA-256 and fields on-device (loopback MFi `127.0.0.1:1`,
  `selftest = false`, gadget disabled, MFi server/Bluetooth/Wi-Fi disabled,
  `persist_dir=/run/catplay-state`) and fails closed unless no
  `/mnt/c2a-root/dev/i2c*` node exists.
- **Real process resolution:** the image init script starts
  `start-stop-daemon --background --make-pidfile ... --startas /bin/sh -- -c
  "/usr/bin/catplay_c2a ..."`, so `/var/run/catplay.pid` may hold the `/bin/sh`
  wrapper. Sample/proof/stop resolve the actual `catplay_c2a` process by
  `/proc/<pid>/root == /mnt/c2a-root` and first cmdline field
  `/usr/bin/catplay_c2a`; stop also kills the wrapper pid after the init stop.

## Wire protocol

Device commands are sent as raw `SH ...` lines WITH the `SH ` prefix; the
Stage-N1 `l3b_init` handler requires that prefix. `--dry-run` prints the exact
full `SH ...` wire lines (all <=1023 bytes, ASCII/tab, checked at compile time)
and no command interpolates CLI arguments into shell text. All lines are
validated with Stage-N1 BusyBox 1.37.0 `sh -n`.

## Exact hardware command (not run by this tool/docs update)

Prerequisite: build and copy the static binary to jLap as
`/home/fowl/v851se-991-bench/v851se-userspace-bench`:

```sh
RUSTFLAGS='-C target-feature=+crt-static' cargo build --release --offline \
  --bin v851se-userspace-bench --target x86_64-unknown-linux-gnu
```

Then on jLap, `sudo` is required because `systemd-run` targets the system
manager (a user unit would run as `fowl`, not root):

```sh
sudo systemd-run --unit=v851se-userspace-991 --property=Type=oneshot --wait --pipe \
  /home/fowl/v851se-991-bench/v851se-userspace-bench \
  --out-dir /home/fowl/v851se-991-bench/out-userspace-8fba0bf4 \
  --rootfs-archive /home/fowl/v851se-991-build/tmp/deploy/images/v851se-yunlian/c2a-initrd-image-v851se-yunlian-20261228063311.tar.gz \
  --window-secs 12
```

The runner also prints
`trust_model=trusted-code-chroot-NOT-containment ...` in its output and summary.
Pass criteria: exit 0, `userspace_passed=true`, `init_rc=0`,
`alive_full_window=true`, `killed=none`, `CLEANUP_VERIFIED`,
`STAGE_N1_UNCHANGED`, `DEADMAN_DISARMED_AFTER_MOUNT_GONE`, plus the log/map/
memory/i2c_fd checks and unchanged gate/STATUS.
