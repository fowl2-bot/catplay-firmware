#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

pkg=/data/workspace/v851se-boot-local-toolchain
src="$PWD/uboot-src"
build="$PWD/build"
out="$PWD/out"
export PATH="$pkg/bin:$pkg/extract/usr/bin:$PATH"
export LD_LIBRARY_PATH="$pkg/extract/usr/lib/x86_64-linux-gnu"
export PKG_CONFIG_PATH="$pkg/extract/usr/lib/x86_64-linux-gnu/pkgconfig"
export PYTHONPATH="$pkg/python"
export SWIG_LIB="$pkg/extract/usr/share/swig4.0"
export BISON_PKGDATADIR="$pkg/extract/usr/share/bison"
export M4="$pkg/extract/usr/bin/m4"
export ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- HOSTCC=gcc
export LC_ALL=C TZ=UTC SOURCE_DATE_EPOCH=1795651200

mkdir -p "$build" "$out"
make -s -C "$src" O="$build" v851se_yunlian_defconfig
"$src/scripts/config" --file "$build/.config" -e SUNXI_FEL_BOOT_WINDOW
make -s -C "$src" O="$build" olddefconfig

for setting in CONFIG_SUNXI_FEL_BOOT_WINDOW=y CONFIG_SUNXI_FEL_BOOT_WINDOW_TIMEOUT=6 \
    CONFIG_SPL_TEXT_BASE=0x20060 CONFIG_SPL_MAX_SIZE=0x1dfa0 \
    CONFIG_SPL_SUNXI_SPI_NAND=y CONFIG_SPL_WATCHDOG=y CONFIG_SPL_WDT=y \
    '# CONFIG_SPL_SUNXI_SPI_NAND_BENCH_RTC is not set'; do
    grep -Fx -- "$setting" "$build/.config"
done

make -C "$src" O="$build" KCFLAGS=-O3 NPROC=8 \
    LTO_FINAL_LDFLAGS='-fuse-linker-plugin -flto=2 -no-pie' -j4 spl/sunxi-spl.bin
cp "$build/spl/sunxi-spl.bin" "$out/sunxi-spl-nand-5sfel.bin"
cp "$build/spl/u-boot-spl" "$out/sunxi-spl-nand-5sfel.elf"

for variant in return entry-0x20; do
    flags=()
    name=sunxi-spl-wdt-fel-probe
    if [[ "$variant" == entry-0x20 ]]; then
        flags=(-DPROBE_ENTRY_0X20)
        name+=-entry-0x20
    fi
    "${CROSS_COMPILE}gcc" -c -mcpu=cortex-a7 -marm "${flags[@]}" \
        wdt-fel-probe.S -o "$build/$name.o"
    "${CROSS_COMPILE}ld" -Ttext=0x28000 -e probe_entry \
        "$build/$name.o" -o "$build/$name.elf"
    "${CROSS_COMPILE}objcopy" -O binary -j .text "$build/$name.elf" "$out/$name.bin"
    "${CROSS_COMPILE}objdump" -d "$build/$name.elf" > "$build/$name.objdump"
done

"${CROSS_COMPILE}objdump" -d "$out/sunxi-spl-nand-5sfel.elf" > "$build/sunxi-spl-nand-5sfel.objdump"
(
    cd "$out"
    sha256sum sunxi-spl-nand-5sfel.bin sunxi-spl-nand-5sfel.elf \
        sunxi-spl-wdt-fel-probe.bin sunxi-spl-wdt-fel-probe-entry-0x20.bin > SHA256SUMS
    sha256sum -c SHA256SUMS
)
