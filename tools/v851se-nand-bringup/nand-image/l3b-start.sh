#!/bin/busybox sh
/bin/busybox ln -sf /bin/busybox /bin/sh
for app in $(/bin/busybox --list); do
    [ "$app" = "busybox" ] && continue
    /bin/busybox ln -sf /bin/busybox "/bin/$app" 2>/dev/null || true
done
/bin/busybox ip link set lo up
/bin/busybox ip addr add 127.0.0.1/8 dev lo 2>/dev/null || true
for i in 1 2 3 4 5; do
    if [ -d /sys/class/net/usb0 ]; then
        /bin/busybox ip addr flush dev usb0 2>/dev/null || true
        /bin/busybox ip addr add 10.42.0.2/24 dev usb0
        /bin/busybox ip link set usb0 up
        break
    fi
    /bin/busybox sleep 1
done
# Try the active overlay first, then the lower root if overlay setup failed
# or it has no staged app. Initramfs staging takes precedence when present.
runtime_root=${1:-}
for root in / "${runtime_root:-/}" /mnt/rootfs; do
    stage="${root%/}/opt/catplay"
    app="$stage/catplay_c2a"
    [ -x "$app" ] || app="$stage/bin/catplay_c2a"
    [ -x "$app" ] || continue

    (
        set -e
        export CATPLAY_STAGE="$stage" CATPLAY_PERSIST=/mnt/persist
        export CATPLAY_ROOTFS="$root"
        export PATH="$stage/bin:$PATH"
        cd "$stage"
        for service in start-bt.sh start-wifi.sh; do
            if [ -r "$stage/$service" ]; then
                /bin/busybox sh "$stage/$service"
            fi
        done
        # Launch a declared musl interpreter using the staged libraries when
        # initramfs lacks it. ARM ELF PT_INTERP is near the front of this build.
        if [ ! -x /lib/ld-musl-armhf.so.1 ] &&
            head -c 8192 "$app" | grep -Fq /lib/ld-musl-armhf.so.1; then
            for loader in "$stage/lib/ld-musl-armhf.so.1" \
                          "$CATPLAY_ROOTFS/lib/ld-musl-armhf.so.1"; do
                if [ -x "$loader" ]; then
                    exec "$loader" --library-path "$stage/lib:$CATPLAY_ROOTFS/lib:$CATPLAY_ROOTFS/usr/lib" "$app"
                fi
            done
        fi
        exec "$app"
    ) >> /var/log/catplay-runtime.log 2>&1
    echo "Stage-N1: staged CatPlay process exited, starting TCP recovery"
    break
done

wifi_stage_limit_512_blocks=8192
wifi_stage_sha256=e96edef06765d5e966b8250b8f050f44892f1713cb076c0cb59528d23cda6578
(
    set -eu
    umask 077
    [ -d /sys/class/net/usb0 ]
    archive=/tmp/catplay-wifi-stage.tar.gz
    while :; do
        echo WIFI_STAGE_WAIT
        if ! (ulimit -f "$wifi_stage_limit_512_blocks" && exec busybox timeout -s TERM 45 busybox nc -l -s 10.42.0.2 -p 9001) > "$archive"; then
            echo WIFI_STAGE_RECEIVE_ENDED
        fi
        if [ "$(busybox sha256sum "$archive")" = "$wifi_stage_sha256  $archive" ]; then
            break
        fi
        rm -f "$archive"
        sleep 1
    done
    tar -xzf "$archive" -C /
    rm -f "$archive"
    /etc/catplay-wifi/start.sh
) > /var/log/catplay-wifi.log 2>&1 &
