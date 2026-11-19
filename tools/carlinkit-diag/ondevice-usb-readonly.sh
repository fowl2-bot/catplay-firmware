#!/bin/sh
# Intended only for an explicitly approved future ADB session on stock Linux.
# No writes, module loads, mounts, gadget changes, power cycling or secrets.
set -u
printf '%s\n' '== running kernel (do not confuse with port kernel) =='
uname -r
printf '%s\n' '== available proc IKCONFIG (existence only) =='
if test -r /proc/config.gz; then echo 'present: /proc/config.gz (retrieve privately)'; else echo 'absent'; fi
printf '%s\n' '== UDC(s) =='
if test -d /sys/class/udc; then ls /sys/class/udc; else echo 'sysfs UDC class absent'; fi
printf '%s\n' '== loaded module names =='
if test -r /proc/modules; then awk '{ print $1 }' /proc/modules; fi
printf '%s\n' '== gadget/configfs mounts =='
if test -r /proc/mounts; then grep -E ' (configfs|functionfs|debugfs) ' /proc/mounts || :; fi
printf '%s\n' '== gadget entry names (no config contents) =='
for p in /sys/kernel/config/usb_gadget /sys/class/android_usb /sys/class/udc; do
 if test -d "$p"; then echo "$p"; ls "$p"; fi
done
printf '%s\n' '== module file names (no binaries) =='
for p in /lib/modules/"$(uname -r)" /lib/modules /usr/lib/modules; do
 if test -d "$p"; then find "$p" -type f -name '*.ko' -print; fi
done
printf '%s\n' '== network interface names (not addresses or credentials) =='
if test -r /proc/net/dev; then awk -F: 'NR > 2 {gsub(/ /,"",$1); print $1}' /proc/net/dev; fi
printf '%s\n' '== USB active driver candidate names =='
for p in /sys/bus/platform/drivers/musb-hdrc /sys/bus/platform/drivers/sunxi-udc /sys/bus/platform/drivers/sunxi_usb_udc; do
 if test -d "$p"; then echo "present: $p"; fi
done
