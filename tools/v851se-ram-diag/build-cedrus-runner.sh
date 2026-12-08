#!/bin/sh
# Offline only. Outputs must be in a private, new directory.
set -eu
umask 077
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
out=$(realpath -m "${1:?provide new private output directory}")
test ! -e "$out"
mkdir "$out"
cc=${CROSS_CC:-arm-linux-gnueabihf-gcc}
python=${PYTHON:-python3}
stress="$here/../cedrus-dashboard-lab/evidence/stress.c"
"$python" - "$stress" "$out/stress.c" <<'PY'
import hashlib, pathlib, sys
source=pathlib.Path(sys.argv[1]).read_bytes()
assert hashlib.sha256(source).hexdigest()=="defafa27f2a6cc2918c01935d01aa35fa5a62d682d3709d3ee4655cb01be1c6f"
assert source.count(b"FRAMES = 90")==1
pathlib.Path(sys.argv[2]).write_bytes(source.replace(b"FRAMES = 90",b"FRAMES = 8"))
PY
"$cc" -O2 -std=c11 -Wall -Wextra -Werror -DTEST_WIDTH=320 -DTEST_HEIGHT=240 \
    -DTEST_BUFS=2 -Dmain=cedrus_stress_main -I "$here/../cedrus-headers" \
    -c "$out/stress.c" -o "$out/stress.o"
"$cc" -static -s -O2 -std=c11 -Wall -Wextra -Werror \
    "$here/cedrus_diag_runner.c" "$out/stress.o" \
    "$here/../cedrus-headers/avc-headers.c" "$here/../cedrus-headers/avc-v4l2.c" \
    -o "$out/cedrus-runner"
"$cc" -Os -std=gnu11 -march=armv7-a -marm -mfloat-abi=soft \
    -DCEDRUS_DIAG -ffreestanding -fomit-frame-pointer -fno-builtin \
    -fno-stack-protector -nostdlib -nostartfiles -static -no-pie \
    -Wl,--build-id=none -Wl,-e,_start "$here/usb_diag_init.c" -o "$out/init"
sha256sum "$out/init" "$out/cedrus-runner"
