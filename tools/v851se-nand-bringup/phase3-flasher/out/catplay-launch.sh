#!/bin/busybox sh
set -eu
root=${CATPLAY_ROOTFS:-/mnt/runtime}
stage="$root/opt/catplay"
exec "$root/lib/ld-musl-armhf.so.1" \
    --library-path "$stage/lib:$root/lib:$root/usr/lib" \
    /mnt/rootfs/opt/catplay/catplay_c2a "$@"
