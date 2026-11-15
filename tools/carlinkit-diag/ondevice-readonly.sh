#!/bin/sh
# Run ONLY after obtaining authorised shell access. No flash, changes, settings or storage writes.
# Example: adb shell sh -s < ondevice-readonly.sh > ondevice.txt
# Note: adb connection/authentication is deliberately outside this script.
export LC_ALL=C
show_file() {
    tag="$1"; path="$2"
    echo "===== $tag ($path) ====="
    if [ -r "$path" ]; then cat "$path" 2>&1; else echo 'not readable'; fi
}
show_glob() {
    tag="$1"; pattern="$2"
    echo "===== $tag ====="
    for path in $pattern; do
        [ -e "$path" ] || continue
        echo "-- $path --"
        [ -r "$path" ] && cat "$path" 2>&1
    done
}
echo "===== CarlinKit non-modifying live diagnostics ====="
date 2>&1
uname -a 2>&1
show_file cpuinfo /proc/cpuinfo
show_file meminfo /proc/meminfo
show_file cmdline /proc/cmdline
show_file partitions /proc/partitions
show_file mtd /proc/mtd
show_file modules /proc/modules
show_file mounts /proc/mounts
echo '===== Device tree ====='
for path in /proc/device-tree/model /proc/device-tree/compatible /sys/firmware/devicetree/base/model /sys/firmware/devicetree/base/compatible; do
    if [ -r "$path" ]; then echo "-- $path --"; tr '\000' '\n' < "$path"; fi
done
show_glob 'UBI name and size' '/sys/class/ubi/ubi*/name /sys/class/ubi/ubi*/data_bytes /sys/class/ubi/ubi*/total_eraseblocks'
show_glob 'MTD device names' '/sys/class/mtd/mtd*/name /sys/class/mtd/mtd*/size'
echo '===== Video / graphics / USB nodes (names and symlinks only) ====='
for pattern in '/dev/video*' '/dev/media*' '/dev/g2d' '/dev/cedar_dev' '/dev/ion' '/dev/dma_heap/*' '/sys/class/video4linux/*' '/sys/class/udc/*' '/sys/class/bluetooth/*'; do
    # Deliberately no double evaluation; glob expanded by the shell within each case.
    case "$pattern" in
      '/dev/video*') ls -ld /dev/video* 2>/dev/null ;;
      '/dev/media*') ls -ld /dev/media* 2>/dev/null ;;
      '/dev/g2d') ls -ld /dev/g2d 2>/dev/null ;;
      '/dev/cedar_dev') ls -ld /dev/cedar_dev 2>/dev/null ;;
      '/dev/ion') ls -ld /dev/ion 2>/dev/null ;;
      '/dev/dma_heap/*') ls -ld /dev/dma_heap/* 2>/dev/null ;;
      '/sys/class/video4linux/*') ls -ld /sys/class/video4linux/* 2>/dev/null ;;
      '/sys/class/udc/*') ls -ld /sys/class/udc/* 2>/dev/null ;;
      '/sys/class/bluetooth/*') ls -ld /sys/class/bluetooth/* 2>/dev/null ;;
    esac
done
echo '===== Finished: no writes were performed ====='
