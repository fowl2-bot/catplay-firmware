#!/bin/bash
# ISSUE176: isolated, offline proper-only candidate. Never loads/executes a device.
set -euo pipefail
umask 077
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
B=/data/workspace/v851se-boot-local-toolchain
S=$(python3 "$ROOT/tools/v851se-ram-diag/prepare_strict_proper.py")
D="$ROOT/build/issue176-private/proper-ram-only"
BASE="$B/build/v851-main/.config"
test "$(sha256sum "$BASE" | cut -d' ' -f1)" = 28d0f4e718a062ecce5208f6c78fef55c4f0d6e8dba2d399f4a32c36322c2947
mkdir -p "$D"
export PATH="$B/bin:$B/extract/usr/bin:$PATH"
export LD_LIBRARY_PATH="$B/extract/usr/lib/x86_64-linux-gnu"
export BISON_PKGDATADIR="$B/extract/usr/share/bison"
export M4="$B/extract/usr/bin/m4"
export PYTHONPATH="$B/build/v851-main/scripts/dtc/pylibfdt"
cp "$BASE" "$D/.config"
"$S/scripts/config" --file "$D/.config" \
  --disable SUNXI_FEL_RECOVERY --disable SPL --disable WDT \
  --disable WATCHDOG --disable WATCHDOG_AUTOSTART --disable SYSRESET_WATCHDOG \
  --disable SYSRESET_WATCHDOG_AUTO --disable WDT_SUNXI \
  --disable MTD --disable CMD_MTD --disable CMD_NAND --disable CMD_SF \
  --disable SPI --disable MMC \
  --set-str BOOTARGS 'rdinit=/init' \
  --set-str BOOTCOMMAND 'setenv bootm_low 40000000; setenv bootm_size 02000000; setenv bootm_mapsize 02000000; setenv initrd_high 41000000; setenv fdt_high 41000000; bootm 41000000#conf-1' \
  --set-val BOOTDELAY -2 --set-val SUNXI_DRAM_MAX_SIZE 0x04000000
make -C "$S" O="$D" CROSS_COMPILE=arm-linux-gnueabihf- HOSTCC="$B/bin/cc" olddefconfig > "$D/config.log" 2>&1
for flag in SPL SUNXI_FEL_RECOVERY MTD SPI MMC WDT WATCHDOG SYSRESET_WATCHDOG; do
  grep -Fx "# CONFIG_$flag is not set" "$D/.config"
done
grep -Fx "CONFIG_SUNXI_DRAM_MAX_SIZE=0x04000000" "$D/.config"
# Private toolchain and existing native pylibfdt; no downloads.
timeout 180 make -j2 -C "$S" O="$D" CROSS_COMPILE=arm-linux-gnueabihf- \
  HOSTCC="$B/bin/cc" DTC="$B/bin/dtc" u-boot.bin > "$D/build.log" 2>&1
python3 "$ROOT/tools/v851se-ram-diag/verify_proper_ram_only.py"
