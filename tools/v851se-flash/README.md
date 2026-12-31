# V851SE USB reflash (RAM flasher)

Flashes an offline-built artifact (`flash-plan.json`, `write-set/`, `flasher/`, `tools/`)
onto a dongle attached by USB to the build host. Writes mtd1, mtd3, mtd4, mtd5.
mtd0 (boot0) and mtd2 (secure_storage) are never written or dumped.

Needs explicit approval for the exact artifact, and the `host:<name>` Orch lease.
The host needs passwordless sudo, `nc`, `xfel` (pinned hash in common.sh),
`arm-linux-gnueabihf-gcc`, and Wi-Fi joined to the dongle AP. persist is
replaced, so dongle settings and pairings are lost (the backup keeps the old ones).

```sh
export ART=<artifact dir> ART_SUMS_SHA=<approved sha256 of $ART/SHA256SUMS>
export EVID=<new evidence dir>; mkdir -p "$EVID"
./to_fel.sh             # record state, reboot production dongle into FEL
./phase0.sh             # boot RAM flasher; stops on unexpected bad blocks
./phase2.sh             # dual-pass backup to $BACKUP_ROOT
./upload_write_set.sh
./phase3.sh             # preflight, dry-runs, writes, readbacks; rolls back on failure
./coldboot.sh           # reset, then USB, Wi-Fi, SSH and HTTP checks
```

`rollback.sh` restores the phase2 backup and can be run by hand with the same
environment. The script names assume the fixed 1 Gbit NAND layout with bad
blocks 972 and 973; another unit needs the plan and `check_bad_blocks` updated.

`./test_rollback_slices.sh` checks the persist slice expectations offline, by running
the real MTD tool against the mock flash of its host tests (needs only `gcc`).

Notes from the e4b7f222 flash (2026-12-31):
- The device console and API listen on port 8080, not 80.
- `flasher-boot` accepts only the pinned RAM U-Boot (`RAM_UBOOT` in common.sh), not the
  artifact's `proof/u-boot-proper.bin`.
- The first serial command after boot can return `ERR invalid_line`; helpers retry.
- `coldboot.sh` only asserts `/props` is 200. Review the other bodies by hand.

Proven path: phase0 through coldboot, run on jLap for e4b7f222. The SSH keepalive fix in
`to_fel.sh` and the port, `/props` assertion and `sudo nmcli` fixes in `coldboot.sh` were
made after that run and have not been re-run on hardware. `rollback.sh` was not exercised.
`XFEL`, `RAM_UBOOT` and `BACKUP_ROOT` default to jLap paths; override them on another host.
