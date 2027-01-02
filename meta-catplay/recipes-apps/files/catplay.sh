#!/bin/sh

### BEGIN INIT INFO
# Provides:          catplay
# Required-Start:    $syslog $local_fs messagebus
# Required-Stop:     
# Default-Start:     2 3 4 5
# Default-Stop:      0 1 6
# Short-Description: CatPlay service
# Description:       CarPlay headunit daemon
### END INIT INFO

. /etc/init.d/functions

catplay_bin=/usr/bin/catplay_c2a
pidfile=/var/run/catplay.pid
logfile=/var/log/catplay.log
props_file=/persist/c2a_config/props.tsv
bt_backend=bluez
bt_backend_env=""
snapshot_dir=/run/catplay
snapshot_export_env=""

# The CatPlay runtime only exports private telemetry when explicitly opted in
# and when /run/catplay already exists as a private 0700 root-owned directory.
# Keep preparation failure non-fatal: CarPlay still runs without telemetry if
# the directory cannot be safely created (never widen the directory mode).
prepare_snapshot_export() {
    snapshot_export_env=""
    # Never let an inherited boot-time value force export when this script's
    # own directory check fails; only the validated env prefix below may opt in.
    unset CATPLAY_PRIVATE_SNAPSHOT_EXPORT
    if [ -L "$snapshot_dir" ]; then
        echo "catplay: WARN: private snapshot directory $snapshot_dir is a symlink; continuing without telemetry export" >>"$logfile" 2>&1 || true
        return 0
    fi
    if mkdir -p "$snapshot_dir" 2>/dev/null \
        && [ -d "$snapshot_dir" ] && [ ! -L "$snapshot_dir" ] \
        && chmod 0700 "$snapshot_dir" 2>/dev/null \
        && chown 0:0 "$snapshot_dir" 2>/dev/null; then
        snapshot_export_env="CATPLAY_PRIVATE_SNAPSHOT_EXPORT=1 "
    else
        echo "catplay: WARN: private snapshot directory $snapshot_dir is unavailable (need 0700 root:root); continuing without telemetry export" >>"$logfile" 2>&1 || true
    fi
}

# Restart-required: read the persisted bt_backend prop each time catplay_c2a
# starts and export it as CATPLAY_BT_BACKEND. Only an unset prop defaults to
# bluez; an explicit kernel value is preserved and any invalid value refuses
# to start instead of silently falling back.
resolve_bt_backend() {
    bt_backend=bluez
    bt_backend_env=""
    unset CATPLAY_BT_BACKEND
    if [ -L "$props_file" ]; then
        echo "catplay: ERROR: $props_file is a symlink; refusing to start" >&2
        return 1
    fi
    if [ ! -e "$props_file" ]; then
        bt_backend_env="CATPLAY_BT_BACKEND=$bt_backend "
        return 0
    fi
    if [ ! -f "$props_file" ] || [ ! -r "$props_file" ]; then
        echo "catplay: ERROR: $props_file is not a readable regular file; refusing to start" >&2
        return 1
    fi
    bt_backend_seen=0
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in
            ''|'#'*) continue ;;
        esac
        rest="$line"
        while :; do
            case "$rest" in
                ' '*|'	'*) rest="${rest#?}" ;;
                *) break ;;
            esac
        done
        first="${rest%%[ 	]*}"
        if [ "$first" != "bt_backend" ]; then
            continue
        fi
        if [ "$bt_backend_seen" -ne 0 ]; then
            echo "catplay: ERROR: duplicate bt_backend in $props_file; refusing to start" >&2
            return 1
        fi
        bt_backend_seen=1
        # Accept only the two exact tab-separated rows. props.rs trims lines
        # and splits strictly on tabs, so whitespace-padded, space-separated,
        # doubled-tab or extra-column variants must never be read differently
        # by the WebUI and this init script.
        case "$line" in
            'bt_backend	enum	bluez,kernel	bluez')
                bt_backend=bluez
                ;;
            'bt_backend	enum	bluez,kernel	kernel')
                bt_backend=kernel
                ;;
            *)
                echo "catplay: ERROR: invalid bt_backend definition in $props_file; refusing to start" >&2
                return 1
                ;;
        esac
    done < "$props_file"
    bt_backend_env="CATPLAY_BT_BACKEND=$bt_backend "
    return 0
}

launch_catplay() {
    prepare_snapshot_export
    start-stop-daemon --start --quiet \
        --background \
        --make-pidfile --pidfile "$pidfile" \
        --startas /bin/sh -- -c "${bt_backend_env}${snapshot_export_env}exec $catplay_bin >>'$logfile' 2>&1"
}

start_catplay() {
    if ! resolve_bt_backend; then
        return 1
    fi
    launch_catplay
}

case "$1" in
    start)
        echo -n "Starting catplay: "
        if ! start_catplay; then
            echo "failed."
            exit 1
        fi
        echo "."
        ;;
    stop)
        echo -n "Stopping catplay: "
        start-stop-daemon --stop --quiet --pidfile "$pidfile"
        echo "."
        ;;
    restart)
        # Validate before stopping so a bad value cannot leave catplay down.
        if ! resolve_bt_backend; then
            echo "Restart refused: invalid bt_backend; leaving running catplay unchanged." >&2
            exit 1
        fi
        echo -n "Stopping catplay: "
        start-stop-daemon --stop --quiet --pidfile "$pidfile"
        echo "."
        echo -n "Starting catplay: "
        if ! launch_catplay; then
            echo "failed."
            exit 1
        fi
        echo "."
        ;;
    reload)
        echo -n "Reloading catplay: "
        # SIGHUP maybe
        echo "......................."
        ;;
    status)
        status_of_proc -p "$pidfile" "$catplay_bin" catplay && exit 0 || exit $?
        ;;
    *)
        echo "Usage: /etc/init.d/catplay {start|stop|restart|reload|status}" >&2
        exit 1
        ;;
esac

exit 0
