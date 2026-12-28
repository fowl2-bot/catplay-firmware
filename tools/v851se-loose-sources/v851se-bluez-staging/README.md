# V851SE BlueZ5 + D-Bus persist-overlay staging

Offline staging for Orch issue #408. No dongle, radio, NAND, partition, or flash operation was performed.

## Layout

`rootfs/` is an overlay-root fragment. Paths under it correspond to paths under the diagnostic overlay mount (`/mnt/runtime` on the live NAND image), not to the host filesystem.

Key contents:

- `usr/bin/dbus-daemon`, `dbus-uuidgen`, `dbus-send`
- `usr/libexec/bluetooth/bluetoothd` and `bluetoothd-logged`
- `usr/lib/libbluetooth.so.3`, `libdbus-1.so.3`, `libexpat.so.1`, `libunwind.so.1`, `libc.so`
- `lib/ld-musl-armhf.so.1` and `lib/libc.musl-armv7.so.1`
- `etc/dbus-1/{system,session}.conf`
- `usr/share/dbus-1/system.conf` and `system.d/bluetooth.conf`
- `etc/bluetooth/main.conf`
- `opt/catplay/start-bluez.sh` draft start/stop/status script

The runtime library closure was checked from ELF `DT_NEEDED` entries. `bluetoothd` needs `libdbus-1.so.3` and musl `libc.so`; `dbus-daemon` additionally needs `libexpat.so.1` and `libunwind.so.1`. No glibc interpreter or glibc loader is present.

## Build provenance

- Intended isolated build directory: `/data/workspace/v851se-kernel-target-trial-20261120/build-bluez-musl`
- Effective dry-run metadata: `DISTRO=c2a-musl`, `TCLIBC=musl`, `TARGET_SYS=arm-oe-linux-musleabi`, `BB_NUMBER_THREADS=2`, `PARALLEL_MAKE=-j2`, `BB_NO_NETWORK=1`
- Dry-run guard: zero `linux-sunxi`, `virtual/kernel`, `Image`, `.config`, or `Module.symvers` references
- Orch operation `op-332-f6gxmn` stopped cleanly at the 35 GiB `/data` floor after 314 attempted tasks; the 30 GiB hard halt was not reached
- The failed isolated TMPDIR was removed. Configuration and logs remain in `build-bluez-musl/`
- Staged package outputs were reused read-only from the earlier successful musl trial build under `/data/workspace/v851se-kernel-target-trial-20261120/build/tmp/work/`; the kernel owner's configuration and kernel state were not modified

The reused BlueZ output includes the C2A atomic-storage patch and `bluetoothd-logged`; the reused D-Bus output includes the minimal message-bus/traditional-activation configuration. The daemon binaries are stripped ARM EABI5 PIE files with `PT_INTERP=/lib/ld-musl-armhf.so.1`; dependency libraries are copied from the musl image/package outputs and may retain debug symbols.

## Draft boot use

After an operator explicitly approves copying the fragment into the persist overlay, extract `rootfs/` into `/mnt/runtime` on the device. Then invoke:

```sh
CATPLAY_ROOTFS=/mnt/runtime CATPLAY_PERSIST=/mnt/persist \
    /bin/busybox sh /mnt/runtime/opt/catplay/start-bluez.sh start
```

The script:

1. Refuses to start unless the existing `hci0` is present. It does not touch the UART or change its 115200 baud setting.
2. Adds `messagebus` (draft UID/GID 100/101) only if absent; the pinned diagnostic rootfs currently contains only root.
3. Ensures a stable D-Bus machine ID, preferring `/mnt/persist/c2a_identity_v1/machine-id`.
4. Starts `dbus-daemon --nofork --config-file=<staged system.conf>` (the config's `<type>system</type>` replaces `--system`) and waits for `/run/dbus/system_bus_socket`.
5. Starts `bluetoothd -n` through the staged musl loader with the staged `main.conf`, then waits for `org.bluez` on the system bus.
6. Exports the HANDOFF-LIVE environment (`CATPLAY_STAGE`, `CATPLAY_PERSIST`, `CATPLAY_ROOTFS`, and `PATH`) plus `DBUS_SYSTEM_BUS_ADDRESS`.

The packaged init scripts are intentionally not staged: they depend on a full SysV function library and C2A identity tooling that the pinned diagnostic rootfs does not ship. The draft script starts the daemons directly.

## Open blockers / cautions

- A fresh isolated rebuild is still blocked by `/data` headroom and pruned native sstate payloads. Restore those payloads or increase headroom before retrying.
- The draft `messagebus` UID/GID should be checked against any future rootfs account changes before deployment.
- The overlay is mounted `nosuid`; D-Bus service activation through `dbus-daemon-launch-helper` is not relied upon. This staging starts `bluetoothd` directly.
- Runtime boot/pairing verification remains intentionally out of scope and requires separate hardware approval.
