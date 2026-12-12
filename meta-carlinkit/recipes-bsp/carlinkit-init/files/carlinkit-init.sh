### BEGIN INIT INFO
# Provides:          carlinkit-init
# Required-Start:    $remote_fs $syslog
# Required-Stop:     $remote_fs $syslog
# Default-Start:     2 3 4 5
# Default-Stop:      0 1 6
# Short-Description: Start my custom service
# Description:       My custom service daemon
### END INIT INFO

# The recipe installs init.sh into ${nonarch_libdir}/${PN}. Overridable so the
# offline fixture can exercise this launcher without a real service or root.
INIT_DIR="${CARLINKIT_INIT_DIR:-/usr/lib/carlinkit-init}"
LOG_FILE="${CARLINKIT_INIT_LOG:-/var/log/carlinkit-init.log}"

case "$1" in
  start)
    echo "Starting carlinkit-mini-init"
    if [ ! -x "$INIT_DIR/init.sh" ]; then
      echo "carlinkit-init: missing executable entrypoint: $INIT_DIR/init.sh" >&2
      exit 1
    fi
    ( cd "$INIT_DIR" && ./init.sh ) > "$LOG_FILE" 2>&1
    rc=$?
    if [ "$rc" -ne 0 ]; then
      echo "carlinkit-init: init.sh failed with exit code $rc (log: $LOG_FILE)" >&2
      exit "$rc"
    fi
    ;;
  stop)
    echo "Stopping carlinkit-mini-init"
    #killall mybinary
    ;;
  restart)
    $0 stop
    $0 start
    ;;
  *)
    echo "Usage: $0 {start|stop|restart}"
    exit 1
esac

exit 0
