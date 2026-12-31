#!/bin/bash
# Record the running dongle's state, then reboot it from production Linux into USB FEL.
source "$(dirname "$0")/common.sh"
verify_artifact
if lsusb | grep -q '1f3a:efe8'; then log "already in FEL"; exit 0; fi
"${DSSH[@]}" 'cat /proc/mtd; cat /proc/cmdline; uptime; sha256sum /dev/mtd0ro /dev/mtd1ro /dev/mtd2ro /dev/mtd3ro /dev/mtd4ro /dev/mtd5ro; echo bad_blocks=$(cat /sys/class/mtd/mtd5/bad_blocks); cat /proc/mounts' > "$EVID/01-device-before.txt" || die "cannot read dongle state over SSH"
# Build the helper from source; it only issues reboot(RESTART2,"usb").
arm-linux-gnueabihf-gcc -marm -nostdlib -static -Os -o "$EVID/reboot_usb_fel" "$SCRIPT_DIR/reboot_usb_fel.c" || die "helper build failed"
"${DSSH[@]}" 'cat > /tmp/reboot_usb_fel && chmod 755 /tmp/reboot_usb_fel && sha256sum /tmp/reboot_usb_fel' < "$EVID/reboot_usb_fel" > "$EVID/02-upload-reboot-helper.txt" || die "helper upload failed"
grep -q "$(sha "$EVID/reboot_usb_fel")" "$EVID/02-upload-reboot-helper.txt" || die "helper hash mismatch on dongle"
"${DSSH[@]}" 'sync; /tmp/reboot_usb_fel' > "$EVID/03-reboot-invoke.txt" 2>&1 || true
wait_usb '1f3a:efe8' 40 || die "FEL not reached"
log "TO_FEL_DONE"
