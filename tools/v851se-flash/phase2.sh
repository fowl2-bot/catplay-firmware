#!/bin/bash
# Dual-pass read-only backup of mtd1,3,4,5 from the RAM flasher. mtd0 and mtd2 are
# hashed on the device only; their contents never leave it.
source "$(dirname "$0")/common.sh"
require_flasher || die "flasher not ready"
set_host_ncm || die "host NCM setup failed"
BK=$BACKUP_ROOT/nand-backup-$(date -u +%Y%m%dT%H%M%SZ)-flash-exec
[ ! -e "$BK" ] || die "backup dir exists"
mkdir -p "$BK/raw" "$BK/metadata"; chmod 700 "$BK" "$BK/raw" "$BK/metadata"
echo "$BK" > "$EVID/backup-dir.txt"
serial_sh_retry 120 'sha256sum /dev/mtd0ro /dev/mtd1ro /dev/mtd2ro /dev/mtd3ro /dev/mtd4ro' "$BK/metadata/pre-hashes.txt" || die "pre hash read failed"
receive() { # file port bytes mode
  python3 - "$@" <<'PY'
import socket,sys
out,port,expect,mode=sys.argv[1],int(sys.argv[2]),int(sys.argv[3]),sys.argv[4]
s=socket.socket(); s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
s.bind(('10.42.0.1',port)); s.listen(1); s.settimeout(120)
c,_=s.accept(); c.settimeout(60); total=0
with open(out,mode) as f:
    while True:
        b=c.recv(262144)
        if not b: break
        f.write(b); total+=len(b)
sys.exit(0 if total==expect else 2)
PY
}
stream() { # dev file port bytes mode skip count label
  local rpid tlog="$BK/metadata/serial-$8.log"
  receive "$2" "$3" "$4" "$5" & rpid=$!
  sleep 1
  serial sh "$TTY" --timeout 300 "busybox dd if=$1 bs=131072 skip=$6 count=$7 2>/dev/null | busybox nc 10.42.0.1 $3; rc=\$?; echo BACKUP_STREAM_DONE rc=\$rc" > "$tlog" 2>&1
  wait "$rpid" && grep -q 'BACKUP_STREAM_DONE rc=0' "$tlog"
}
for spec in "1 uboot 3145728" "3 fit_a 16777216" "4 fit_b 16777216" "5 persist 95420416"; do
  set -- $spec; idx=$1; name=$2; size=$3
  for pass in 1 2; do
    f="$BK/raw/mtd${idx}.${name}.pass${pass}.bin"; port=$((9200+idx*10+pass*2))
    log "backup mtd$idx $name pass$pass"
    if [ "$idx" = 5 ]; then
      stream /dev/mtd5ro "$f" $port 47710208 wb 0 364 "mtd5-p$pass-h1" && stream /dev/mtd5ro "$f" $((port+1)) 47710208 ab 364 364 "mtd5-p$pass-h2" || die "capture failed mtd5 pass$pass"
    else
      stream /dev/mtd${idx}ro "$f" $port "$size" wb 0 $((size/131072)) "mtd$idx-p$pass" || die "capture failed mtd$idx pass$pass"
    fi
    [ "$(stat -c %s "$f")" = "$size" ] || die "backup size mismatch $f"
  done
  cmp -s "$BK/raw/mtd${idx}.${name}.pass1.bin" "$BK/raw/mtd${idx}.${name}.pass2.bin" || die "dual-pass differs mtd$idx"
  if [ "$idx" != 5 ]; then grep -q "$(sha "$BK/raw/mtd${idx}.${name}.pass1.bin")  /dev/mtd${idx}ro" "$BK/metadata/pre-hashes.txt" || die "backup differs from device mtd$idx"; fi
done
(cd "$BK" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS && sha256sum -c SHA256SUMS >/dev/null) || die "backup verify failed"
log "PHASE2_BACKUP_DONE BK=$BK sums=$(sha "$BK/SHA256SUMS")"
