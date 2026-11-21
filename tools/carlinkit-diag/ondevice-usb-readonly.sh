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
printf '%s\n' '== specific gadget ownership (UDC names only; no serial strings) =='
for gadget in sunxi g1; do
 p=/sys/kernel/config/usb_gadget/$gadget
 if test -d "$p"; then
  echo "gadget: $gadget"
  if test -r "$p/UDC"; then
   printf '%s ' 'bound UDC:'
   cat "$p/UDC"
  else
   echo 'bound UDC: unknown'
  fi
  if test -d "$p/functions"; then
   echo 'function instance names:'
   ls "$p/functions"
  fi
  # Only enumerate names and link targets within the gadget; never print
  # serial strings or arbitrary config attributes. The existing bound sunxi
  # gadget may already provide an appropriate function without new roots.
  if test -d "$p/configs"; then
   echo 'configuration names and function link targets:'
   for config in "$p"/configs/*; do
    test -d "$config" || continue
    printf 'config: %s\n' "${config##*/}"
    for link in "$config"/*; do
     test -L "$link" || continue
     case "${link##*/}" in
      *.*)
       target=$(readlink "$link" 2>/dev/null) || target=unavailable
       case "$target" in
        ../*|../../functions/*|../../../functions/*)
         printf 'function link: %s -> %s\n' "${link##*/}" "$target" ;;
        *) printf 'function link: %s -> [unrecognised target]\n' "${link##*/}" ;;
       esac ;;
     esac
    done
   done
  fi
  if test -r "$p/functions/ffs.adb/ready"; then
   echo 'FunctionFS adb readiness value (not USB handshake proof):'
   cat "$p/functions/ffs.adb/ready"
  fi
 else
  echo "gadget absent: $gadget"
 fi
done
printf '%s\n' '== USB FunctionFS endpoint directory names (NOT contents) =='
if test -d /dev/usb-ffs/adb; then ls /dev/usb-ffs/adb; else echo 'ADB FunctionFS mountpoint absent'; fi
printf '%s\n' '== current daemon presence (process names only, no args) =='
adbd_count=0
adbd_ffs_ep0_fd_count=0
adbd_fd_observable=yes
for comm in /proc/[0-9]*/comm; do
 if test -r "$comm"; then
  name=
  IFS= read -r name < "$comm" || :
  if test "${name:-}" = adbd; then
   adbd_count=$((adbd_count + 1))
   # Inspect only the specific FunctionFS endpoint, never expose other fd paths.
   pid_dir=${comm%/comm}
   if command -v readlink >/dev/null 2>&1 && test -r "$pid_dir/fd"; then
    for fd in "$pid_dir"/fd/*; do
     actual=$(readlink "$fd" 2>/dev/null) || continue
     if test "$actual" = /dev/usb-ffs/adb/ep0; then
      adbd_ffs_ep0_fd_count=$((adbd_ffs_ep0_fd_count + 1))
     fi
    done
   else
    adbd_fd_observable=no
   fi
  fi
 fi
done
printf 'adbd process count: %s\n' "$adbd_count"
if test "$adbd_fd_observable" = yes; then
 printf 'adbd open FunctionFS ep0 fd count: %s\n' "$adbd_ffs_ep0_fd_count"
else
 printf '%s\n' 'adbd open FunctionFS ep0 fd count: unknown'
fi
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
