#!/bin/sh
set -eu
cd "$(dirname "$0")"
toolchain=${TOOLCHAIN:-/data/workspace/v851se-boot-local-toolchain}
target_tools="$toolchain/extract/usr/bin/arm-linux-gnueabihf"
gcc="$toolchain/bin/arm-linux-gnueabihf-gcc"
export LD_LIBRARY_PATH="$toolchain/extract/usr/lib/x86_64-linux-gnu:$toolchain/extract/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export TMPDIR="$PWD/out"
mkdir -p out

set -- -Os -std=gnu11 -Wall -Wextra -Werror -mcpu=cortex-a7 -marm -mgeneral-regs-only \
    -ffreestanding -fno-builtin -fno-stack-protector -nostdlib -nostartfiles \
    -static -no-pie -Wl,--build-id=none -Wl,-e,_start
work=$(mktemp -d "$TMPDIR/.build.XXXXXX")
trap 'rm -f "$work/"*; rmdir "$work"' EXIT
"$gcc" "$@" v851se_spinand_ro_dump.c -o "$work/v851se_spinand_ro_dump"
"$gcc" "$@" -fpie -fvisibility=hidden -fno-unwind-tables -fno-asynchronous-unwind-tables \
    -Wl,-T,fel_spinand_probe_sram.ld fel_spinand_probe_sram.c -o "$work/probe.elf"
"$target_tools-objcopy" -O binary "$work/probe.elf" "$work/fel_spinand_probe_sram.bin"
(cd "$work" && sha256sum v851se_spinand_ro_dump fel_spinand_probe_sram.bin > SHA256SUMS)
mv "$work/v851se_spinand_ro_dump" "$work/fel_spinand_probe_sram.bin" "$work/SHA256SUMS" out/
