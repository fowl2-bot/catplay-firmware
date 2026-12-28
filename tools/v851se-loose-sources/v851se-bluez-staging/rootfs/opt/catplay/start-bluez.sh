#!/bin/busybox sh
# Draft offline-staged BlueZ/D-Bus startup for the V851SE diagnostic overlay.
# The kernel/DT already configures the existing hci0 UART at 115200; this script
# does not touch the adapter, load modules, or change the baud rate.
set -eu
umask 022

root=${CATPLAY_ROOTFS:-/mnt/runtime}
persist=${CATPLAY_PERSIST:-/mnt/persist}
export CATPLAY_STAGE="$root/opt/catplay"
export CATPLAY_PERSIST="$persist"
export CATPLAY_ROOTFS="$root"
export PATH="$CATPLAY_STAGE/bin:$root/usr/bin:$root/usr/sbin:$PATH"
export DBUS_SYSTEM_BUS_ADDRESS="unix:path=/run/dbus/system_bus_socket"

loader="$root/lib/ld-musl-armhf.so.1"
libs="$root/usr/lib:$root/lib"
dbus="$root/usr/bin/dbus-daemon"
uuidgen="$root/usr/bin/dbus-uuidgen"
dbsend="$root/usr/bin/dbus-send"
bluetoothd="$root/usr/libexec/bluetooth/bluetoothd"

for file in "$loader" "$dbus" "$uuidgen" "$dbsend" "$bluetoothd"; do
    [ -x "$file" ] || { echo "start-bluez: missing executable $file" >&2; exit 1; }
done
[ -d /sys/class/bluetooth/hci0 ] || {
    echo 'start-bluez: hci0 is absent; refusing to start against another adapter' >&2
    exit 1
}

# The pinned diagnostic rootfs only contains root. D-Bus drops privileges to
# messagebus, so add the standard account if it is not already present.
if ! grep -q '^messagebus:' /etc/group 2>/dev/null; then
    echo 'messagebus:x:101:' >> /etc/group
fi
if ! grep -q '^messagebus:' /etc/passwd 2>/dev/null; then
    echo 'messagebus:x:100:101:messagebus:/var/lib/dbus:/bin/false' >> /etc/passwd
fi

mkdir -p /run/dbus /var/lib/dbus /var/log
chown messagebus:messagebus /run/dbus /var/lib/dbus 2>/dev/null || true
chmod 0755 /run/dbus
chmod 0700 /var/lib/dbus

# Keep the machine ID stable in the persist overlay. Prefer the enrolled C2A
# identity when present; otherwise dbus-uuidgen creates /var/lib/dbus/machine-id
# in the overlay upper layer on first boot.
if [ ! -s /var/lib/dbus/machine-id ]; then
    if [ -s /mnt/persist/c2a_identity_v1/machine-id ]; then
        cp /mnt/persist/c2a_identity_v1/machine-id /var/lib/dbus/machine-id
    else
        "$loader" --library-path "$libs" "$uuidgen" --ensure=/var/lib/dbus/machine-id
    fi
fi
chmod 0644 /var/lib/dbus/machine-id

start_dbus() {
    if [ -s /run/dbus/pid ] && kill -0 "$(cat /run/dbus/pid)" 2>/dev/null; then
        echo 'start-bluez: dbus-daemon already running'
        return 0
    fi
    rm -f /run/dbus/pid /run/dbus/system_bus_socket
    "$loader" --library-path "$libs" "$dbus" --nofork \
        --config-file="$root/usr/share/dbus-1/system.conf" \
        > /var/log/dbus-daemon.log 2>&1 &
    pid=$!
    echo "$pid" > /run/dbus/pid
    i=0
    while [ "$i" -lt 20 ]; do
        [ -S /run/dbus/system_bus_socket ] && return 0
        kill -0 "$pid" 2>/dev/null || break
        i=$((i + 1))
        sleep 1
    done
    echo 'start-bluez: dbus-daemon did not create its system socket' >&2
    tail -20 /var/log/dbus-daemon.log >&2 2>/dev/null || true
    kill "$pid" 2>/dev/null || true
    rm -f /run/dbus/pid
    return 1
}

start_bluetoothd() {
    if [ -s /run/bluetoothd.pid ] && kill -0 "$(cat /run/bluetoothd.pid)" 2>/dev/null; then
        echo 'start-bluez: bluetoothd already running'
        return 0
    fi
    rm -f /run/bluetoothd.pid
    # Invoke the ELF daemon through the staged musl loader. The packaged
    # bluetoothd-logged wrapper cannot be passed to ld-musl because it is a
    # shell script; direct -n startup provides the same foreground/logged path.
    "$loader" --library-path "$libs" "$bluetoothd" -n \
        --configfile="$root/etc/bluetooth/main.conf" \
        >> /var/log/bluetooth.log 2>&1 &
    pid=$!
    echo "$pid" > /run/bluetoothd.pid
    i=0
    while [ "$i" -lt 20 ]; do
        if busybox timeout 2 "$loader" --library-path "$libs" "$dbsend" \
            --system --print-reply --dest=org.freedesktop.DBus / \
            org.freedesktop.DBus.GetNameOwner string:org.bluez \
            > /dev/null 2>&1; then
            echo "start-bluez: org.bluez ready (dbus pid $(cat /run/dbus/pid), bluetoothd pid $pid)"
            return 0
        fi
        kill -0 "$pid" 2>/dev/null || break
        i=$((i + 1))
        sleep 1
    done
    echo 'start-bluez: bluetoothd did not acquire org.bluez' >&2
    tail -20 /var/log/bluetooth.log >&2 2>/dev/null || true
    kill "$pid" 2>/dev/null || true
    rm -f /run/bluetoothd.pid
    return 1
}

case "${1:-start}" in
    start)
        start_dbus
        start_bluetoothd
        ;;
    stop)
        for pidfile in /run/bluetoothd.pid /run/dbus/pid; do
            if [ -s "$pidfile" ]; then
                kill "$(cat "$pidfile")" 2>/dev/null || true
                rm -f "$pidfile"
            fi
        done
        rm -f /run/dbus/system_bus_socket
        ;;
    status)
        for pidfile in /run/dbus/pid /run/bluetoothd.pid; do
            if [ -s "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
                echo "$pidfile: running pid $(cat "$pidfile")"
            else
                echo "$pidfile: stopped"
            fi
        done
        ;;
    *)
        echo "Usage: $0 {start|stop|status}" >&2
        exit 2
        ;;
esac
