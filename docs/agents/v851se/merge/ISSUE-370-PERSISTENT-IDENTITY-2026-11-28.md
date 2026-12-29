# ISSUE-370 — V851SE persistent service identities

2026-11-28 AEDT. Base `3ca0ac918554173c2b7f0eae82d6c8a976e9e337`. Scope exact Yunlian V851SE, SysV startup; no changes to boot/USB/recovery control code, physical partitions or original production TMPDIR. The identity helper is packaged as a machine-specific dependency of both services. No baked ID or pre-generated key for this board; force-variable override to legacy key generation is rejected. The previous other-board behavior is retained. Dropbear's existing default no-root-login policy remains; arbitrary extra flags are intentionally not consumed on this board because they can choose another host key or trigger generation. Port and NO_START remain configurable. The board-specific init scripts derive from the pinned OE-Core 2025.89 Dropbear and 1.16.2 D-Bus scripts, with the existing D-Bus copyright notice retained.

## Enrollment and ordinary boot

Explicit first-install enrollment via the local console on a normal boot with the real persistent volume mounted RW: `/usr/sbin/c2a-device-identity enroll`. Never invoke enrollment automatically at normal boot: an erased or replaced established persist partition cannot be distinguished from a factory-fresh one. An operator must explicitly authorize first enrollment or restore the prior identity. The helper requires a single exact `/persist` mount rooted at the filesystem root, RW, with the exact named MTD and either matching `/dev/mtdblockN` JFFS2 or matching `/dev/ubiN_0` UBIFS and UBI sysfs MTD association; root-owned 0755 mount root. Recovery and `c2a_no_ovl` tokens, tmpfs, wrong MTD, stacked mount, read-only or missing volume refuse enrollment and service starts. This is a deliberately strict contract; actual mount naming/mode on the production image must be checked before device enrollment.

Exclusive mkdir creates `/persist/c2a_identity_v1` once, with separate mode-0700 private key directory and root-owned 0600 RSA key, root-owned 0644 machine-id, and a 0600 `enrolled` marker written only after both generators and validators succeed and sync succeeds. A partial store blocks re-enrollment; restore from backup or explicitly reconcile as a separate operator recovery action. Normal startup only validates, never mutates identities. Both D-Bus lookup paths are installed as symlinks to the same persistent file; the directory is root-owned 0755. Existing key/ID bytes are not overwritten. The service scripts fail before launching a daemon if validation fails. Stop paths remain available. Recovery USB gadget behavior is not modified; network services on recovery/no-overlay are intentionally denied. No SSH authentication-policy expansion or hardware activation is authorized by this issue.

## Evidence and limits

* Six focused Python tests passed with mock generators and again using the actual retained ARM Dropbear 2025.89 `dropbearmulti` and D-Bus 1.16.2 `dbus-uuidgen` via existing `qemu-arm` 10.2.0 and the target recipe sysroots (42.6 seconds). Tests exercise explicit enrollment/reuse/no re-enrollment, independent devices, missing/corrupt/unsafe keys and IDs, partial enrollment, UBI/JFFS2 selection and tmpfs/RO/wrong-MTD/recovery/stacked mount denial. Test shell is a private copy with fixture paths and test uid; actual device mount and init execution are not simulated as a live boot. The real target generators run only on temporary test files; no credentials printed or retained. Init start/restart guards are covered by source assertions. Mock sync avoids flushing host disks. Shell syntax and git diff checks passed.
* Actual isolated BitBake Tinfoil recipe parsing with explicit pinned OE recipes and project bbappends, separate local.conf/TMPDIR/cache, network disabled. Verified exact board `PACKAGE_ARCH=v851se_yunlian`, `SRC_URI` includes guarded scripts, both service RDEPENDS include helper, pregen=0, legacy D-Bus ID=0; helper compatible with exact board, BusyBox dependency present. Both sibling recipes omit helper and scripts, retain legacy settings. Forced `C2A_DROPBEAR_KEY_PREGEN:forcevariable=1` rejected at parse. The direct -b dump alone did not include appends, and restricted recipe-name graph lacked dependencies; Tinfoil explicit append parsing resolves the metadata question, not the full graph. Private evidence under `build/issue370-private` includes `candidate-final-{dropbear,dbus,identity}.json`, `sibling-{dropbear,dbus}.json`, `negative-pregen.log`, `parse.py`, QEMU wrappers. Original production artifacts accessed read-only. No target package rebuild, rootfs integration, physical reboot or USB-recovery runtime test performed; these are subsequent production image and hardware gates. No claim that SSH is currently reachable.

Reproduce host tests `python3 -m unittest discover -s .ci/tests -p test_v851se_device_identity.py`; provide `C2A_TEST_DROPBEARKEY` and `C2A_TEST_DBUS_UUIDGEN` paths to isolated QEMU wrappers for the actual ARM generator run. Future package build must verify installed ownership/modes/symlinks, absence of baked identities, no alternate key-generating service, package closure, and real mount source/mode. First-install console enrollment and reboot continuity are hardware acceptance steps, not proven by this offline work.

## Rev 3–4 update (2026-12-29): first-boot enrollment on exact fresh persist

The earlier rule that ordinary boot must never enroll was superseded after a
first boot of the production image showed `bluetoothd` failing closed at
`/etc/init.d/dbus-1` (`c2a-device-identity check-dbus`) because the factory
`persist.ubi` contains no enrolled identity. The revised contract keeps every
check validator-only (`check-ssh`/`check-dbus` still never create files) and
keeps explicit `enroll`; it adds one narrowly gated `first-boot` mode called by
`BootUltra::boot_early` on V851SE Yunlian only after the verified writable
flash `/persist` mount succeeds and before early radio/D-Bus starts. It
enrolls only when the store is absent/not partial and the mounted volume is
the exact factory-fresh image: `hello.txt` must be a root-owned 0644 regular
file of 20 bytes containing `Hello from Yocto!!!\n`, and `/persist` may
contain only `hello.txt`, `etc`, `run`, `var`. An erased marker, extra
post-boot state, a symlink, recovery/`c2a_no_ovl`, tmpfs, read-only or wrong
MTD, or any existing/partial store refuses and fails closed. Successful
enrollment still uses the exclusive `mkdir` claim and fresh per-device random
RSA host key plus random machine-id; idempotent subsequent boots report
already-enrolled without rewriting bytes. Unit tests cover fresh enrollment,
idempotence, partial/existing store refusal, extra-state/marker mismatch,
recovery/tmpfs/wrong-UBI refusal, and boot early-path gating (`check-dbus`
still fails closed if identity is missing/corrupt). On-target verification on
the sealed dongle with the exact factory `persist.ubi` is recorded in
`docs/V851SE-991-FLASH-READINESS.md` §9. Specifically, rev/4 PHRAM evidence
`/home/fowl/v851se-991-bench/out-phram-test/rev4-final-run-20261229T013717Z`
(code/tool head `f570421ec25fd968bd78e110e10161b15d15b5d6`, artifact dir
`/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/`)
shows `c2a-device-identity: first-boot enrolled` at dmesg line 189 before the
first `INIT START dbus-1` at line 203, `check-ssh`/`check-dbus` rc=0, and an
idempotent rerun logging `already enrolled` with unchanged key/machine-id
hashes; no shared identity was present. Rev/3 evidence
`/home/fowl/v851se-991-bench/out-phram-test/rev3-final-run-20261228T231243Z`
showed the same ordering and idempotence.
