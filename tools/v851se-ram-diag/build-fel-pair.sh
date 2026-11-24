#!/bin/bash
# Offline only; produces private helper and proper artifacts, no USB commands.
set -euo pipefail
umask 077
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
B=/data/workspace/v851se-boot-local-toolchain
S=$(python3 "$ROOT/tools/v851se-ram-diag/prepare_strict_proper.py")
D="$ROOT/build/issue176-private/fel-helper"
BASE="$B/build/v851-fel/.config"
test "$(sha256sum "$BASE" | cut -d' ' -f1)" = 378100677200b199ec2bd82ada2ac8080c73408c5751a55a00eee1502bc89dfb
mkdir -p "$D"
export PATH="$B/bin:$B/extract/usr/bin:$PATH"
export LD_LIBRARY_PATH="$B/extract/usr/lib/x86_64-linux-gnu"
export BISON_PKGDATADIR="$B/extract/usr/share/bison"
export M4="$B/extract/usr/bin/m4"
export PYTHONPATH="$B/build/v851-main/scripts/dtc/pylibfdt"
cp "$BASE" "$D/.config"
"$S/scripts/config" --file "$D/.config" --disable SUNXI_FEL_RECOVERY \
  --set-val SUNXI_DRAM_MAX_SIZE 0x04000000
make -C "$S" O="$D" CROSS_COMPILE=arm-linux-gnueabihf- HOSTCC="$B/bin/cc" olddefconfig > "$D/config.log" 2>&1
for flag in CONFIG_SPL=y CONFIG_SPL_TEXT_BASE=0x28060 CONFIG_SPL_SUNXI_FORCE_BOOT_DEVICE_BOARD=y '# CONFIG_SUNXI_FEL_RECOVERY is not set' CONFIG_SUNXI_DRAM_MAX_SIZE=0x04000000; do
  grep -Fx "$flag" "$D/.config"
done
timeout 180 make -j2 -C "$S" O="$D" CROSS_COMPILE=arm-linux-gnueabihf- \
  HOSTCC="$B/bin/cc" DTC="$B/bin/dtc" spl/sunxi-spl.bin > "$D/build.log" 2>&1
sha256sum "$D/spl/sunxi-spl.bin"
bash "$ROOT/tools/v851se-ram-diag/build-proper-ram-only.sh"
python3 "$ROOT/tools/v851se-ram-diag/verify_fel_pair.py"
