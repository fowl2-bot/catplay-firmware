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
feature_env=""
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

# Restart-required: read the persisted bt_backend and opt-in CatPlay feature
# props each time catplay_c2a starts and export them as CATPLAY_* variables.
# Unset props keep safe defaults: CATPLAY_BT_BACKEND=bluez, boolean feature
# variables unset, and CATPLAY_BITSTREAM_SPLICE=off. Any invalid or duplicate
# managed row refuses to start instead of silently falling back.
resolve_bt_backend() {
    bt_backend=bluez
    bt_backend_env=""
    feature_env=""
    now_playing=0
    device_time=0
    sync_os_clock=0
    telemetry=0
    experimental_features=0
    vehicle_emulator=0
    idle_gap_overlay=0
    capture_unknowns=0
    bitstream_splice=off
    unset CATPLAY_BT_BACKEND
    unset CATPLAY_NOW_PLAYING
    unset CATPLAY_DEVICE_TIME
    unset CATPLAY_SYNC_OS_CLOCK
    unset CATPLAY_TELEMETRY
    unset CATPLAY_EXPERIMENTAL_FEATURES
    unset CATPLAY_VEHICLE_EMULATOR
    unset CATPLAY_IDLE_GAP_OVERLAY
    unset CATPLAY_CAPTURE_UNKNOWNS
    unset CATPLAY_BITSTREAM_SPLICE
    if [ -L "$props_file" ]; then
        echo "catplay: ERROR: $props_file is a symlink; refusing to start" >&2
        return 1
    fi
    if [ -e "$props_file" ]; then
        if [ ! -f "$props_file" ] || [ ! -r "$props_file" ]; then
            echo "catplay: ERROR: $props_file is not a readable regular file; refusing to start" >&2
            return 1
        fi
        seen_props=" "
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
            case "$first" in
                bt_backend|now_playing|device_time|sync_os_clock|telemetry|experimental_features|vehicle_emulator|idle_gap_overlay|capture_unknowns|bitstream_splice)
                    ;;
                *)
                    continue
                    ;;
            esac
            case "$seen_props" in
                *" $first "*)
                    echo "catplay: ERROR: duplicate $first in $props_file; refusing to start" >&2
                    return 1
                    ;;
            esac
            seen_props="$seen_props$first "
            # Accept only the exact tab-separated rows. props.rs trims lines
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
                'now_playing	bool	-	true')
                    now_playing=1
                    ;;
                'now_playing	bool	-	false')
                    now_playing=0
                    ;;
                'device_time	bool	-	true')
                    device_time=1
                    ;;
                'device_time	bool	-	false')
                    device_time=0
                    ;;
                'sync_os_clock	bool	-	true')
                    sync_os_clock=1
                    ;;
                'sync_os_clock	bool	-	false')
                    sync_os_clock=0
                    ;;
                'telemetry	bool	-	true')
                    telemetry=1
                    ;;
                'telemetry	bool	-	false')
                    telemetry=0
                    ;;
                'experimental_features	bool	-	true')
                    experimental_features=1
                    ;;
                'experimental_features	bool	-	false')
                    experimental_features=0
                    ;;
                'vehicle_emulator	bool	-	true')
                    vehicle_emulator=1
                    ;;
                'vehicle_emulator	bool	-	false')
                    vehicle_emulator=0
                    ;;
                'idle_gap_overlay	bool	-	true')
                    idle_gap_overlay=1
                    ;;
                'idle_gap_overlay	bool	-	false')
                    idle_gap_overlay=0
                    ;;
                'capture_unknowns	bool	-	true')
                    capture_unknowns=1
                    ;;
                'capture_unknowns	bool	-	false')
                    capture_unknowns=0
                    ;;
                'bitstream_splice	enum	off,diagnostics,experimental	off')
                    bitstream_splice=off
                    ;;
                'bitstream_splice	enum	off,diagnostics,experimental	diagnostics')
                    bitstream_splice=diagnostics
                    ;;
                'bitstream_splice	enum	off,diagnostics,experimental	experimental')
                    # CatPlay runtime accepts bottom-strip, not experimental.
                    bitstream_splice=bottom-strip
                    ;;
                *)
                    echo "catplay: ERROR: invalid $first definition in $props_file; refusing to start" >&2
                    return 1
                    ;;
            esac
        done < "$props_file"
    fi
    bt_backend_env="CATPLAY_BT_BACKEND=$bt_backend "
    feature_env=""
    if [ "$now_playing" -eq 1 ]; then
        feature_env="${feature_env}CATPLAY_NOW_PLAYING=1 "
    fi
    if [ "$device_time" -eq 1 ]; then
        feature_env="${feature_env}CATPLAY_DEVICE_TIME=1 "
    fi
    if [ "$sync_os_clock" -eq 1 ]; then
        feature_env="${feature_env}CATPLAY_SYNC_OS_CLOCK=1 "
    fi
    if [ "$telemetry" -eq 1 ]; then
        feature_env="${feature_env}CATPLAY_TELEMETRY=1 "
    fi
    if [ "$experimental_features" -eq 1 ]; then
        feature_env="${feature_env}CATPLAY_EXPERIMENTAL_FEATURES=1 "
    fi
    if [ "$vehicle_emulator" -eq 1 ]; then
        feature_env="${feature_env}CATPLAY_VEHICLE_EMULATOR=1 "
    fi
    if [ "$idle_gap_overlay" -eq 1 ]; then
        feature_env="${feature_env}CATPLAY_IDLE_GAP_OVERLAY=1 "
    fi
    if [ "$capture_unknowns" -eq 1 ]; then
        feature_env="${feature_env}CATPLAY_CAPTURE_UNKNOWNS=1 "
    fi
    feature_env="${feature_env}CATPLAY_BITSTREAM_SPLICE=$bitstream_splice "
    return 0
}

launch_catplay() {
    prepare_snapshot_export
    start-stop-daemon --start --quiet \
        --background \
        --make-pidfile --pidfile "$pidfile" \
        --startas /bin/sh -- -c "${bt_backend_env}${feature_env}${snapshot_export_env}exec $catplay_bin >>'$logfile' 2>&1"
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
            echo "Restart refused: invalid catplay props; leaving running catplay unchanged." >&2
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
