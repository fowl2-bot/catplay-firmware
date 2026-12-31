#!/bin/bash
# From the RAM flasher (or FEL): reset into NAND boot, then run the live checks.
source "$(dirname "$0")/common.sh"
C=$EVID/coldboot; mkdir -p "$C"
WIFI_CON=${WIFI_CON:-c2a-flash-temp}
if ! lsusb | grep -q '1f3a:efe8'; then
  for i in 1 2 3 4 5 6; do serial cmd "$TTY" --timeout 5 REBOOT_FEL >> "$C/01-reboot-fel.txt" 2>&1; wait_usb '1f3a:efe8' 6 && break; done
fi
lsusb | grep -q '1f3a:efe8' || die "FEL not reached"
sudo -n "$XFEL" reset > "$C/02-xfel-reset.log" 2>&1 || die "xfel reset failed"
wait_usb '05ac:12a8' 90 || die "production gadget 05ac:12a8 did not enumerate"
lsusb > "$C/03-lsusb.txt"
ok=0
for i in $(seq 1 60); do
  ping -c1 -W1 "$DONGLE" >/dev/null 2>&1 && { ok=1; break; }
  [ $((i%10)) = 5 ] && sudo -n nmcli con up "$WIFI_CON" >> "$C/04-wifi.txt" 2>&1
  sleep 2
done
[ "$ok" = 1 ] || die "dongle Wi-Fi not reachable"
sleep 15
"${DSSH[@]}" 'uname -a; uptime; ps; cat /proc/mounts; sha256sum /dev/mtd0ro /dev/mtd2ro' > "$C/05-ssh.txt" 2>&1 || die "SSH failed"
grep -v grep "$C/05-ssh.txt" | grep -q 'carlinkit_otalib' || die "carlinkit_otalib not running"
: > "$C/06-http-codes.txt"
for p in / /props /api/v1/diagnostics/audio/negotiation /api/v1/diagnostics/system /api/v1/diagnostics/health; do
  n=$(echo "$p" | tr '/' '_')
  curl -sS -m10 -o "$C/06$n.body" -w "$p %{http_code}\n" "http://$DONGLE:$HTTP_PORT$p" >> "$C/06-http-codes.txt" || echo "$p curl-failed" >> "$C/06-http-codes.txt"
done
cat "$C/06-http-codes.txt" | tee -a "$EVID/run.log"
grep -qx '/props 200' "$C/06-http-codes.txt" || die "/props did not return 200"
log "COLDBOOT_DONE (review /props and negotiation bodies in $C)"
