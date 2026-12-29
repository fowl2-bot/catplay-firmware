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

start_catplay() {
    prepare_snapshot_export
    start-stop-daemon --start --quiet \
        --background \
        --make-pidfile --pidfile "$pidfile" \
        --startas /bin/sh -- -c "${snapshot_export_env}exec $catplay_bin >>'$logfile' 2>&1"
}

case "$1" in
    start)
        echo -n "Starting catplay: "
        start_catplay
        echo "."
        ;;
    stop)
        echo -n "Stopping catplay: "
        start-stop-daemon --stop --quiet --pidfile "$pidfile"
        echo "."
        ;;
    restart)
        echo -n "Stopping catplay: "
        start-stop-daemon --stop --quiet --pidfile "$pidfile"
        echo "."
        echo -n "Starting catplay: "
        start_catplay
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
