#!/bin/sh
# Bounded HOST-only V851SE regression acceptance; never invokes BitBake,
# downloads sources, accesses USB hardware, or publishes firmware.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

# A second integration ChatGPT run once moved this worktree's HEAD during a
# fixture run. Fail instead of claiming an exact-source pass on a moving tree.
START_HEAD=$(git rev-parse HEAD)
START_BRANCH=$(git symbolic-ref --quiet --short HEAD)
if ! git diff --quiet HEAD --; then
    echo 'V851SE offline acceptance: tracked source dirty before tests' >&2
    exit 2
fi

# Every optional/native fixture must be supplied explicitly. An absent fixture
# must fail this wrapper, not silently turn production evidence into a skip.
for var in V851SE_CPP V851SE_DTC V851SE_DTB_HEADER_CACHE \
    V851SE_MKIMAGE V851SE_LIBFDT V851SE_COMPONENT_BUILD_ROOT \
    V851SE_COMPONENT_FIT V851SE_COMPONENT_DTB V851SE_READELF \
    V851SE_COMPONENT_FIT_GZIP V851SE_COMPONENT_FIT_EXTERNAL \
    V851SE_LEGACY_NO_RAMDISK_FIT V851SE_LEGACY_YOCTO_DTB \
    V851SE_UBOOT_TREE V851SE_HOST_CC ARM_GNU_TOOLCHAIN_BIN \
    AIC8800_SOURCE BUSYBOX_SOURCE V851SE_HOST_LIBDIR; do
    eval 'value=${'"$var"'-}'
    if [ -z "$value" ] || [ ! -e "$value" ]; then
        printf 'V851SE offline acceptance: missing required private input %s\n' "$var" >&2
        exit 2
    fi
done

if [ "$(git -C "$V851SE_UBOOT_TREE" rev-parse HEAD)" != \
     '3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7' ]; then
    echo 'V851SE offline acceptance: unexpected pinned U-Boot base' >&2
    exit 2
fi
if [ "$(git -C "$AIC8800_SOURCE" rev-parse HEAD)" != \
     '6e076049b719ac2ff7ce5c92786a680407b11cdb' ]; then
    echo 'V851SE offline acceptance: unexpected pinned public AIC source' >&2
    exit 2
fi

# Host-only wrapper and binutils are cached independently of kernel worker;
# do not modify or invoke that worker's LLVM/native BitBake build directory.
export PATH="$(dirname -- "$V851SE_DTC"):$ARM_GNU_TOOLCHAIN_BIN:$PATH"
export LD_LIBRARY_PATH="$V851SE_HOST_LIBDIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export V851SE_SANITIZERS=1

# Tests deliberately may skip OE-Core in this checkout. Pin/BitBake effective
# metadata and real ARM/production FIT checks remain separate, blocking gates.
echo 'V851SE HOST-only acceptance: integration'
python3 -m unittest discover -s .ci/tests -p 'test_*.py' -q
echo 'V851SE HOST-only acceptance: boot/SPI-NAND/FIT fixtures'
python3 -m unittest discover -s .ci/boot -p 'test_*.py' -q
echo 'V851SE HOST-only acceptance: kernel artifact/Kconfig/DTB/gadget fixtures'
python3 .ci/check-v851se-kernel-artifacts-test.py -q
python3 .ci/check-v851se-kernel-config-test.py -q
python3 .ci/check-v851se-kernel-dtb-contract-test.py \
    --cpp "$V851SE_CPP" --dtc "$V851SE_DTC" \
    --header-cache "$V851SE_DTB_HEADER_CACHE" > /dev/null
python3 .ci/check-v851se-kernel-gadget-abi-test.py -q
echo 'V851SE HOST-only acceptance: pinned AIC/BusyBox source and ARM fixtures'
python3 -m unittest discover -s tools/v851se-wireless -p 'test_*.py' -q
echo 'V851SE HOST-only acceptance: runtime and stock USB diagnostics'
python3 -m unittest discover -s .ci/runtime -p 'test_*.py' -q
python3 -m unittest discover -s tools/carlinkit-diag/tests -p 'test_*.py' -q
python3 .ci/check-v851se-config.py
REPORT=$(mktemp)
trap 'rm -f "$REPORT"' EXIT HUP INT TERM
python3 .ci/v851se-root-medium-proof.py --report "$REPORT"
python3 - "$REPORT" <<'PY'
import json,sys
j=json.load(open(sys.argv[1]))
assert j['rootfs_bootability_verified'] is False
assert j['flashable'] is False
assert j['production_fit_placements_verified'] is False
print('V851SE HOST-only matrix PASS; root, target ABI, production FIT and release remain UNVERIFIED')
PY
if [ "$(git rev-parse HEAD)" != "$START_HEAD" ] ||
   [ "$(git symbolic-ref --quiet --short HEAD)" != "$START_BRANCH" ] ||
   ! git diff --quiet HEAD --; then
    echo 'V851SE offline acceptance: worktree changed during tests; discard results' >&2
    exit 3
fi
printf 'V851SE host source unchanged throughout: %s\n' "$START_HEAD"
