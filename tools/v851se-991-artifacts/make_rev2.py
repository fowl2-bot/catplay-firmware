#!/usr/bin/env python3
"""Derive app-smoke-5842ffbb-rev2 from the frozen rev1 package (review: CHANGES NEEDED)."""

import hashlib
import os
import shutil
import subprocess

BASE = "/data/workspace/v851se-991-artifacts"
OLD = f"{BASE}/app-smoke-5842ffbb"
NEW = f"{BASE}/app-smoke-5842ffbb-rev2"

shutil.rmtree(NEW, ignore_errors=True)
os.makedirs(NEW)
for d in ("stage", "diag7"):
    shutil.copytree(f"{OLD}/{d}", f"{NEW}/{d}")
shutil.copy2(f"{OLD}/RUNBOOK.md", f"{NEW}/RUNBOOK.md")
shutil.copy("/tmp/op-11188-ct28e0.sh", f"{NEW}/recover-stage-n1.sh")
os.chdir(NEW)
os.remove("stage/SHA256SUMS")


def sub(path, old, new):
    text = open(path).read()
    assert text.count(old) == 1, (path, old, text.count(old))
    open(path, "w").write(text.replace(old, new))


sub(
    "stage/run/c2a-A.toml",
    "[mfi.i2c]\nbus_offset = 0\ndev_addr = 16\ntimeout_ms = 1000\n",
    "# Loopback remote signer: never contacted with the gadget disabled, and no I2C open.\n"
    '[mfi.client]\nremote = "127.0.0.1:1"\n',
)

S = "stage/smoke-run.sh"
sub(S, "found without ps/pidof", "found without ps/pidof; prints one match")
sub(
    S,
    "WINDOW=${WINDOW:-20}",
    "WINDOW=${WINDOW:-15}      # the diag SH command is killed after 30 s\n"
    "NFILES=8            # entries expected in SHA256SUMS\n"
    "MAXSAMPLES=25       # hard bound on the watchdog loop",
)
sub(
    S,
    "cmd_gate() {",
    r"""up_s() { cut -d. -f1 /proc/uptime; }

# diag busybox has neither `sha256sum -c` nor `find -type`
verify_stage() {
  n=; listed=" SHA256SUMS "   # diag ash has no arithmetic: count with dots
  while read -r exp rel; do
    [ -f "$R/$rel" ] && [ ! -L "$R/$rel" ] || return 1
    set -- $(sha256sum "$R/$rel")
    [ "$1" = "$exp" ] || return 1
    listed="$listed$rel "; n="$n."
  done < "$R/SHA256SUMS"
  [ ${#n} -eq $NFILES ] || return 1
  for p in $(cd "$R" && find .); do
    rel=${p#./}
    [ -L "$R/$rel" ] && return 1
    [ -d "$R/$rel" ] && continue
    case "$rel" in obs/*|state/*) continue;; esac
    case "$listed" in *" $rel "*) ;; *) return 1;; esac
  done
}

cmd_gate() {""",
)
sub(S, "( cd $R && sha256sum -c SHA256SUMS ) >/dev/null 2>&1 || fail stage_hash", "verify_stage || fail stage_hash")
sub(S, "busybox timeout -s TERM $WINDOW $R", "busybox timeout -s TERM -k 5 $WINDOW $R")
sub(
    S,
    """  T=$!
  sleep 1
  # timeout runs the app as its child
  APP=$(find_app)
  echo "RUN timeout_pid=$T app_pid=$APP"
  I=0; KILLED=none
""",
    """  T=$!
  # busybox timeout execs the app in place (a detached watcher signals it): $T is the app
  trap 'kill -KILL $T 2>/dev/null' EXIT
  trap 'exit 1' HUP INT TERM
  echo "RUN uptime_start_s=$(up_s)"
  sleep 1
  APP=$T
  echo "RUN app_pid=$APP"
  I=; KILLED=none
""",
)
sub(
    S,
    """    [ -n "$APP" ] || APP=$(find_app)
    ST=""; [ -n "$APP" ] && ST=$(""",
    """    [ -n "$MA" ] || MA=0   # unreadable memory state kills the app
    [ -n "$SZ" ] || SZ=0
    ST=$(""",
)
sub(S, "t=$I mem_kb", "t=${#I} mem_kb")
for why in ("mem", "log"):
    sub(
        S,
        f'then KILLED={why}; kill -TERM $T 2>/dev/null; [ -n "$APP" ] && kill -KILL $APP 2>/dev/null; fi',
        f"then KILLED={why}; kill -KILL $T 2>/dev/null; fi",
    )
sub(S, 'if [ $I -eq 5 ] && [ -n "$APP" ]; then', "if [ ${#I} -eq 5 ] && [ -r /proc/$APP/maps ]; then")
sub(S, "| head -20\n", "| head -n 40\n")
sub(
    S,
    """| grep -E 'socket|/dev/' | head; }""",
    """| grep -E 'socket|/dev/' | head -n 20
        echo "i2c_fds=$(ls -l /proc/$APP/fd 2>/dev/null | grep -c /dev/i2c)"; }""",
)
sub(
    S,
    """    I=$((I+1)); sleep 1
  done
  wait $T; RC=$?
  echo "SMOKE_RC=$RC killed=$KILLED (124 = alive until the bounded TERM)"
""",
    """    I="$I."
    [ ${#I} -gt $MAXSAMPLES ] && { KILLED=overrun; kill -KILL $T 2>/dev/null; break; }
    sleep 1
  done
  wait $T; RC=$?
  echo "RUN uptime_end_s=$(up_s)"
  trap - EXIT HUP INT TERM
  ALIVE=no
  # only the timeout watcher sends TERM, so 143/124 without a watchdog kill means a full window
  if [ $KILLED = none ]; then
    case $RC in 124|143) ALIVE=yes;; esac
  fi
  echo "SMOKE_RC=$RC killed=$KILLED samples=${#I} alive_full_window=$ALIVE"
  sleep 1
  [ -z "$(find_app)" ] && echo "RUN app_gone=ok" || echo "RUN app_STILL_RUNNING pid=$(find_app)"
""",
)
sub(S, "head -c 3000 $R/obs/app.log", "dd if=$R/obs/app.log bs=1 count=3000 2>/dev/null")
sub(S, "dmesg | tail -15", "dmesg | tail -n 15")
sub(
    S,
    """cmd_clean() {
  p=$(find_app); [ -n "$p" ] && kill -KILL $p 2>/dev/null
  cd /""",
    """cmd_clean() {
  # must run from a copy outside $R: the shell holds its script file open
  case "$0" in "$R"/*) fail clean_from_stage;; esac
  I=
  while p=$(find_app); [ -n "$p" ]; do
    [ ${#I} -lt 8 ] || fail app_will_not_exit
    kill -KILL $p 2>/dev/null; I="$I."; sleep 1
  done
  cd /""",
)

book = open("RUNBOOK.md").read()
book = book.replace("# #991 app-only tmpfs smoke:", "# #991 app-only tmpfs smoke rev2:")
head = book[: book.index("## Run sequence")]
i, j = head.index("- Stage archive"), head.index("- Source of runtime bytes")
head = (
    head[:i]
    + "- Stage archive c2a-app-smoke-stage.tgz @TGZ@ (@SIZE@ B; contains SHA256SUMS @SUMS@ and smoke-run.sh @SCRIPT@).\n"
    + head[j:]
)
tail = """## Run sequence (needs independent review, verified rollback, joint device approvals/leases first)
Resources: device:v851se-stock-usb + host:laptop-wsl-usb-operator. Every SH line is under the diag init's 1023-byte limit; each command is killed after 30 s.
Any failure or missing SMOKE_/GATE_/CLEAN_ marker: stop, run step 6, then step 7. No retries in the same boot.
0. STATUS shows installed Stage-N1, zero_nand=0, udc configured. Boot #7 exactly as op-11163 (SPL, proper, FIT exact readbacks) -> STATUS zero_nand=1, version "#7".
1. SH `ip addr show dev usb0 | grep -q '10.42.0.2/24' && mkdir -p /mnt/c2a && mount -t tmpfs -o size=12m,mode=0700 tmpfs /mnt/c2a && echo MOUNT_OK`
2. SH `(busybox timeout -s TERM -k 5 60 busybox nc -l -s 10.42.0.2 -p 9002 </dev/null | gunzip | tar -x -C /mnt/c2a) >/tmp/stage.log 2>&1 &`
   Host sends the tgz to 10.42.0.2:9002 (NCM; if usb0 vanishes, abort; no serial bulk transfer).
3. After the send completes, verify before executing anything from the stage:
   SH `cd /mnt/c2a && [ "$(sha256sum SHA256SUMS)" = "@SUMS@  SHA256SUMS" ] && [ "$(sha256sum smoke-run.sh)" = "@SCRIPT@  smoke-run.sh" ] && cp smoke-run.sh /tmp/smoke-run.sh && echo STAGE_PINNED`
   (`run` additionally verifies all 8 listed files and rejects unlisted files or symlinks.) On mismatch: SH `rm -rf /mnt/c2a/*`, then steps 6-7.
4. SH `sh /mnt/c2a/smoke-run.sh gate` -> GATE_DONE, no SMOKE_FAIL.
5. Phase A: SH `sh /mnt/c2a/smoke-run.sh run A` (selftest=false, loopback MFi client so no I2C open; gadget, BT, wifi, MFi server disabled).
   Phase B only with separate approval (reads the MFi chip over i2c-gpio): `run B`.
6. SH `sh /tmp/smoke-run.sh clean` -> CLEAN mount_gone=ok (if step 3 never copied it, skip to step 7: the power cycle discards tmpfs). STATUS still zero_nand=1 with the single catplay_diag gadget.
7. Recovery (host side): `ssh -o BatchMode=yes -o StrictHostKeyChecking=yes jlap-build sh -s < recover-stage-n1.sh`
   (the exact script of op-11188-ct28e0, also used by op-17230-crkm08 and op-17234-ex9eh8: RTC S3 `rtcwake -m mem -s 40`, then STATUS). Require STAGE_N1_RECOVERY_VERIFIED. If it fails, keep the leases and report.

## Pass criteria for phase A
alive_full_window=yes (rc 143 or 124, no watchdog kill); app.log shows "Booting!!", "Calling start()", "Gadget manager is disabled", "Started"; proof-5s.txt maps list catplay_c2a and the 4 libs and i2c_fds=0; VmRSS/VmHWM/Threads recorded; MemAvailable never below 12288; gadgets/nets unchanged; app_gone=ok; no mtd; no NAND write.
An early exit is valid evidence of a failure: record rc, app.log, dmesg tail.

## Host checks done (not target proof)
The packaged ARM binary ran under qemu-arm with the phase-A config: reached "Started" and stayed up until the bounded TERM. smoke-run.sh ran under the diag7 busybox 1.37.0 (qemu-arm) with a wrapper loader.

## Known gaps
1. Behaviour on the target kernel with no dbus-daemon/BlueZ is unknown until run.
2. NCM dropped once in op-11163 evidence; the shell itself is serial.
3. EROFS e256f82c..9417 bytes not independently diffed against the tar.gz (same build; no fsck.erofs locally).
4. MemAvailable on #7 is unrecorded (#6: 48852 KiB); the gate records it, and `run` refuses below 32768.
"""
assert "$((" not in open(S).read(), "diag ash cannot do arithmetic"
book = head + tail

files = ["bin/catplay_c2a", "lib/libc.so", "lib/libdbus-1.so.3", "lib/libopus.so.0", "lib/libunwind.so.1",
         "run/c2a-A.toml", "run/c2a-B.toml", "smoke-run.sh"]


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


with open("stage/SHA256SUMS", "w") as f:
    f.writelines(f"{sha('stage/' + n)}  {n}\n" for n in files)
os.chmod("stage/SHA256SUMS", 0o600)
subprocess.run(
    "set -o pipefail; tar --sort=name --mtime='2026-12-28 00:00Z' --owner=0 --group=0 --numeric-owner "
    "-C stage -cf - SHA256SUMS bin lib run smoke-run.sh | gzip -9n > c2a-app-smoke-stage.tgz",
    shell=True, check=True, executable="/bin/bash",
)
for key, value in {
    "@TGZ@": sha("c2a-app-smoke-stage.tgz"),
    "@SIZE@": str(os.path.getsize("c2a-app-smoke-stage.tgz")),
    "@SUMS@": sha("stage/SHA256SUMS"),
    "@SCRIPT@": sha("stage/smoke-run.sh"),
}.items():
    book = book.replace(key, value)
open("RUNBOOK.md", "w").write(book)

top = ["RUNBOOK.md", "c2a-app-smoke-stage.tgz", "recover-stage-n1.sh"] + [f"diag7/{n}" for n in sorted(os.listdir("diag7"))]
with open("SHA256SUMS-ALL", "w") as f:
    f.writelines(f"{sha(n)}  ./{n}\n" for n in top)
print(open("SHA256SUMS-ALL").read())
print("max runbook line", max(map(len, book.splitlines())))
