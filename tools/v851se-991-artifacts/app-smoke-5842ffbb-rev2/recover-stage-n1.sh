set -eu
test "$(cat /sys/power/mem_sleep)" = "s2idle [deep]"
test "$(cat /sys/class/power_supply/AC/online)" = "1"
test -z "$(cat /sys/class/rtc/rtc0/wakealarm)"
test -z "$(ip -4 addr show dev enx0256851e0001 2>/dev/null || true)"
before_id="$(cat /proc/sys/kernel/random/boot_id)"
sudo -n rtcwake -m mem -s 40 -d /dev/rtc0
after_id="$(cat /proc/sys/kernel/random/boot_id)"
test "$before_id" = "$after_id"
test -z "$(cat /sys/class/rtc/rtc0/wakealarm)"
test -z "$(ip -4 addr show dev enx0256851e0001 2>/dev/null || true)"
sudo -n python3 - <<'PY'
import os, pathlib, select, subprocess, termios, time, tty

serial = pathlib.Path("/dev/serial/by-id/usb-CatPlay_V851SE_Stage-N1_Composite_7.2.13-c2a_RAM-ONLY-L3B-if00")

def devices(vid):
    return subprocess.run(["lsusb", "-d", vid], capture_output=True, text=True, timeout=3).stdout.strip().splitlines()

end = time.monotonic() + 30
while time.monotonic() < end:
    if len(devices("1d6b:0104")) == 1 and not devices("1f3a:efe8") and serial.exists():
        break
    time.sleep(0.5)
else:
    raise RuntimeError("Stage-N1 USB composite device did not re-enumerate within 30s")

def query_status(path):
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        drain = time.monotonic() + 1.5
        while time.monotonic() < drain:
            if select.select([fd], [], [], 0.1)[0]:
                try:
                    os.read(fd, 65536)
                except BlockingIOError:
                    pass
        termios.tcflush(fd, termios.TCIFLUSH)
        os.write(fd, b"\nSTATUS\n")
        data = b""
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if select.select([fd], [], [], 0.2)[0]:
                try:
                    data += os.read(fd, 8192)
                except BlockingIOError:
                    pass
                except (OSError, termios.error):
                    break
            if b"STATUS udc=" in data and b"7.2.13-c2a" in data:
                break
        return data
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSANOW, old)
        except (OSError, termios.error):
            pass
        os.close(fd)

r = b""
for attempt in range(3):
    try:
        r = query_status(serial)
        if b"Linux version 7.2.13-c2a " in r and b"STATUS udc=" in r:
            break
    except (OSError, termios.error) as exc:
        print("Read-only STATUS retry", exc, flush=True)
    time.sleep(1)

print(r.decode(errors="replace")[-1000:], flush=True)
assert b"Linux version 7.2.13-c2a " in r and b"STATUS udc=" in r and b"zero_nand=0" in r
print("STAGE_N1_RECOVERY_VERIFIED", flush=True)
PY
