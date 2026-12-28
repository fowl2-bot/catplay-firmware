#!/usr/bin/env bash
# Offline build of the CatPlay V851SE FORESEE F35SQA001G boot chain:
#   1. sunxi-spl-f35sqa001g-5sfel.bin   SPL with the 6 s ROM FEL window
#   2. sunxi-spl-f35sqa001g-gp2only.bin SPL, explicit GP2 FEL fallback
#   3. u-boot-f35sqa001g.bin + uboot-proper-fit.itb
# U-Boot proper firmware FIT (crc32 verified by SPL) for the 3 MiB
# NAND slot at 0x100000 (block 8).
# No dongle, live USB, FEL, jLap or hardware command is used.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

pkg=/data/workspace/v851se-boot-local-toolchain
src="$PWD/uboot-src"
out="$PWD/out"
build5="$PWD/build-5sfel"
build2="$PWD/build-gp2only"
export PATH="$pkg/bin:$pkg/extract/usr/bin:$PATH"
export LD_LIBRARY_PATH="$pkg/extract/usr/lib/x86_64-linux-gnu"
export PKG_CONFIG_PATH="$pkg/extract/usr/lib/x86_64-linux-gnu/pkgconfig"
export PYTHONPATH="$pkg/python"
export SWIG_LIB="$pkg/extract/usr/share/swig4.0"
export BISON_PKGDATADIR="$pkg/extract/usr/share/bison"
export M4="$pkg/extract/usr/bin/m4"
export ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- HOSTCC=gcc
export LC_ALL=C TZ=UTC SOURCE_DATE_EPOCH=1795651200

MAKEFLAGS=(-C "$src" KCFLAGS=-O3 NPROC=8
	   LTO_FINAL_LDFLAGS='-fuse-linker-plugin -flto=2 -no-pie' -j4)

check_settings() {
	local build="$1"
	shift
	for setting in "$@"; do
		grep -Fx -- "$setting" "$build/.config"
	done
}

check_absent() {
	local build="$1" symbol="$2"
	if grep -q "^CONFIG_${symbol}=y" "$build/.config"; then
		echo "$build/.config unexpectedly enables CONFIG_${symbol}" >&2
		return 1
	fi
}

mkdir -p "$out"

# ---------------------------------------------------------------------------
# Variant A: 6-second timed ROM FEL window + F35SQA001G SPI NAND boot.
# Also produces U-Boot proper and the SPL-loadable firmware FIT.
# ---------------------------------------------------------------------------
rm -rf "$build5"
mkdir -p "$build5"
make -s -C "$src" O="$build5" f35sqa001g_yunlian_defconfig
"$src/scripts/config" --file "$build5/.config" -e SUNXI_FEL_BOOT_WINDOW
make -s -C "$src" O="$build5" olddefconfig
check_settings "$build5" \
	CONFIG_SUNXI_FEL_BOOT_WINDOW=y CONFIG_SUNXI_FEL_BOOT_WINDOW_TIMEOUT=6 \
	CONFIG_SPL_TEXT_BASE=0x20060 CONFIG_SPL_MAX_SIZE=0x1dfa0 \
	CONFIG_SPL_SUNXI_SPI_NAND=y CONFIG_SPL_WATCHDOG=y CONFIG_SPL_WDT=y \
	CONFIG_SPL_SUNXI_SPI_NAND_CLOCK_HZ=24000000 \
	'# CONFIG_SPL_SUNXI_SPI_NAND_SAMPLING is not set' \
	'# CONFIG_SPL_SUNXI_SPI_NAND_BENCH_RTC is not set' \
	CONFIG_SPL_SUNXI_SPI_NAND_MFR=0xcd \
	CONFIG_SPL_SUNXI_SPI_NAND_DEVID=0x71 \
	CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=2048 \
	CONFIG_SPL_SUNXI_SPI_NAND_OOB_SIZE=64 \
	CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK=64 \
	CONFIG_SPL_SUNXI_SPI_NAND_PAGE_COUNT=65536 \
	CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK=8 \
	CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT=24 \
	CONFIG_SPL_SUNXI_SPI_NAND_IO_CHUNK=2048 \
	CONFIG_SPL_SUNXI_SPI_NAND_ECC_MASK=0x20 \
	CONFIG_SPL_SUNXI_SPI_NAND_ECC_UNCORRECTABLE=0x20 \
	CONFIG_HUSH_PARSER=y CONFIG_CMD_WDT=y CONFIG_CMD_MTD=y \
	CONFIG_SPL_LOAD_FIT=y CONFIG_SPL_FIT_HASH_VERIFY=y \
	CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES=y CONFIG_SPL_CRC32=y
check_absent "$build5" SUNXI_FEL_EXPLICIT_ONLY
make "${MAKEFLAGS[@]}" O="$build5" u-boot.bin spl/sunxi-spl.bin
cp "$build5/spl/sunxi-spl.bin" "$out/sunxi-spl-f35sqa001g-5sfel.bin"
cp "$build5/spl/u-boot-spl" "$out/sunxi-spl-f35sqa001g-5sfel.elf"
cp "$build5/u-boot.bin" "$out/u-boot-f35sqa001g.bin"

# Firmware FIT: mkimage/dtc resolve /incbin/ against the working
# directory, so stage the U-Boot proper binary next to the .its file.
stage="$(mktemp -d "$PWD/build-fitstage.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
cp "$out/u-boot-f35sqa001g.bin" "$stage/"
cp "$PWD/its/uboot-proper-f35sqa001g.its" "$stage/"
(
	cd "$stage"
	"$build5/tools/mkimage" -f uboot-proper-f35sqa001g.its \
		"$out/uboot-proper-fit.itb"
	"$build5/tools/dumpimage" -l "$out/uboot-proper-fit.itb"
)

# ---------------------------------------------------------------------------
# Variant B: explicit GP2 fallback, no timed window, no automatic GP2
# arming (CONFIG_SUNXI_FEL_EXPLICIT_ONLY).
# ---------------------------------------------------------------------------
rm -rf "$build2"
mkdir -p "$build2"
make -s -C "$src" O="$build2" f35sqa001g_yunlian_defconfig
"$src/scripts/config" --file "$build2/.config" -e SUNXI_FEL_EXPLICIT_ONLY
make -s -C "$src" O="$build2" olddefconfig
check_settings "$build2" \
	'# CONFIG_SUNXI_FEL_BOOT_WINDOW is not set' \
	CONFIG_SUNXI_FEL_EXPLICIT_ONLY=y \
	CONFIG_SPL_TEXT_BASE=0x20060 CONFIG_SPL_MAX_SIZE=0x1dfa0 \
	CONFIG_SPL_SUNXI_SPI_NAND=y CONFIG_SPL_WATCHDOG=y CONFIG_SPL_WDT=y \
	CONFIG_SPL_SUNXI_SPI_NAND_CLOCK_HZ=24000000 \
	'# CONFIG_SPL_SUNXI_SPI_NAND_SAMPLING is not set' \
	'# CONFIG_SPL_SUNXI_SPI_NAND_BENCH_RTC is not set' \
	CONFIG_SPL_SUNXI_SPI_NAND_MFR=0xcd \
	CONFIG_SPL_SUNXI_SPI_NAND_DEVID=0x71 \
	CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=2048 \
	CONFIG_SPL_SUNXI_SPI_NAND_OOB_SIZE=64 \
	CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK=64 \
	CONFIG_SPL_SUNXI_SPI_NAND_PAGE_COUNT=65536 \
	CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK=8 \
	CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT=24 \
	CONFIG_SPL_SUNXI_SPI_NAND_IO_CHUNK=2048 \
	CONFIG_SPL_SUNXI_SPI_NAND_ECC_MASK=0x20 \
	CONFIG_SPL_SUNXI_SPI_NAND_ECC_UNCORRECTABLE=0x20
make "${MAKEFLAGS[@]}" O="$build2" spl/sunxi-spl.bin
cp "$build2/spl/sunxi-spl.bin" "$out/sunxi-spl-f35sqa001g-gp2only.bin"
cp "$build2/spl/u-boot-spl" "$out/sunxi-spl-f35sqa001g-gp2only.elf"

# ---------------------------------------------------------------------------
# Disassembly evidence and checksums.
# ---------------------------------------------------------------------------
"${CROSS_COMPILE}objdump" -d "$out/sunxi-spl-f35sqa001g-5sfel.elf" \
	> "$build5/sunxi-spl-f35sqa001g-5sfel.objdump"
"${CROSS_COMPILE}objdump" -d "$out/sunxi-spl-f35sqa001g-gp2only.elf" \
	> "$build2/sunxi-spl-f35sqa001g-gp2only.objdump"
"$pkg/bin/dtc" -I dtb -O dts "$build5/dts/dt.dtb" \
	> "$build5/u-boot-control-dtb.dts"
(
	cd "$out"
	sha256sum sunxi-spl-f35sqa001g-5sfel.bin sunxi-spl-f35sqa001g-5sfel.elf \
		sunxi-spl-f35sqa001g-gp2only.bin sunxi-spl-f35sqa001g-gp2only.elf \
		u-boot-f35sqa001g.bin uboot-proper-fit.itb > SHA256SUMS
	sha256sum -c SHA256SUMS
)
