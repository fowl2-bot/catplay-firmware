#!/bin/sh
# build.sh — offline build + verification for the V851SE MTD/UBI tool.
#
# Builds and runs the host unit test suite (mocked /sys/class/mtd, mocked
# MTD/UBI ioctls, synthetic 128 MiB flash), cross-compiles the freestanding
# static ARMv7 binary, verifies its ELF headers (ET_EXEC, no PT_INTERP, no
# .dynamic, raw svc #0 syscalls, MTD/UBI ioctl constants in the code) and
# writes + verifies out/SHA256SUMS.
#
# Everything is offline: no network, no live hardware, no orch, no xfel.
set -eu
cd "$(dirname "$0")"

TOOLCHAIN=${TOOLCHAIN:-/data/workspace/v851se-boot-local-toolchain}
HOSTCC="$TOOLCHAIN/bin/gcc"
ARMCC="$TOOLCHAIN/bin/arm-linux-gnueabihf-gcc"
EXTRACT="$TOOLCHAIN/extract"
READELF="$EXTRACT/usr/bin/arm-linux-gnueabihf-readelf"
OBJDUMP="$EXTRACT/usr/bin/arm-linux-gnueabihf-objdump"

# The toolchain's cc1/as/ld and the binutils need these two settings.
export LD_LIBRARY_PATH="$EXTRACT/usr/lib/x86_64-linux-gnu:$EXTRACT/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PATH="$EXTRACT/usr/bin:$PATH"

mkdir -p out

echo "== 1/4 host unit tests (mocked sysfs/ioctls, synthetic flash) =="
"$HOSTCC" -O2 -g -std=gnu11 -Wall -Wextra -DHOST_TEST \
    -o out/test_v851se_mtd_ubi_tool test_v851se_mtd_ubi_tool.c
out/test_v851se_mtd_ubi_tool

echo "== 2/4 freestanding static ARMv7 target build =="
"$ARMCC" -Os -std=gnu11 -Wall -Wextra \
    -fno-builtin -fno-stack-protector -nostdlib -nostartfiles \
    -static -no-pie -Wl,--build-id=none -Wl,-e,_start \
    -o out/v851se_mtd_ubi_tool v851se_mtd_ubi_tool.c

echo "== 3/4 ELF verification (ET_EXEC, no PT_INTERP, no .dynamic, svc #0) =="
"$READELF" -h -l out/v851se_mtd_ubi_tool > out/readelf.txt
"$OBJDUMP" -d out/v851se_mtd_ubi_tool > out/objdump.txt

grep -q "Class:.*ELF32" out/readelf.txt || { echo "FAIL: not ELF32"; exit 1; }
grep -q "Machine:.*ARM" out/readelf.txt || { echo "FAIL: not ARM"; exit 1; }
grep -q "Type:.*EXEC" out/readelf.txt || { echo "FAIL: not ET_EXEC"; exit 1; }
if grep -q "INTERP" out/readelf.txt; then echo "FAIL: PT_INTERP present"; exit 1; fi
if grep -qE "\.dynamic|\.interp" out/readelf.txt; then
    echo "FAIL: dynamic/interp section present"; exit 1
fi

# raw Linux syscalls: svc #0 in the syscall wrapper and in _start
[ "$(grep -c "svc" out/objdump.txt)" -ge 2 ] || { echo "FAIL: no svc #0"; exit 1; }
# ioctl numbers verified against the 7.2.13-c2a UAPI (also _Static_asserted
# at compile time in v851se_mtd_ubi_tool.c)
for c in 80204d01 40084d02 40084d0b 40186f40 40986f00; do
    grep -q "0x$c" out/objdump.txt || { echo "FAIL: ioctl constant 0x$c missing"; exit 1; }
done
# entry point: _start loads argc/argv, calls tool_main, exit_group(248)
grep -q "<_start>:" out/objdump.txt || { echo "FAIL: no _start"; exit 1; }
grep -q "<tool_main>:" out/objdump.txt || { echo "FAIL: no tool_main"; exit 1; }

echo "ELF OK: ELF32 ARM ET_EXEC, no PT_INTERP, no .dynamic, svc #0 syscalls,"
echo "       MEMGETINFO/MEMERASE/MEMGETBADBLOCK/UBI_IOCATT/UBI_IOCMKVOL present"

echo "== 4/4 SHA256SUMS =="
(cd out && sha256sum v851se_mtd_ubi_tool ../v851se_mtd_ubi_tool.c > SHA256SUMS)
(cd out && sha256sum -c SHA256SUMS)

echo
echo "build OK: out/v851se_mtd_ubi_tool (ARMv7), all host tests passed"
