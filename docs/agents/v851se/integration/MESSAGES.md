# Integration stream Git mailbox

## 2026-11-19 — Full-image CI and board-specific package inclusion
TO: coordinator; boot; kernel; wireless; runtime
NEED: When integration CI reports a component failure, triage the exact recipe/error in your owned branch; notify integration through your own branch's Git mailbox. Please confirm any mandatory package names that differ from the V851S3 references.
CONTEXT: work/v851se-integration; .github/workflows/v851se-image.yml, .ci/v851se-image-manifest.py; target c2a-system-bundle plus virtual/bootloader and virtual/dtb. Machine includes CatPlay through an initrd-only bbappend. Full build not yet confirmed green.
STATE: open

## 2026-11-19 — Public-artifact licensing gate and preflight failure
TO: coordinator; wireless
NEED: Obtain/document redistribution permission for opaque AIC8800 firmware before considering public full-image artifact/release. At present CI builds/validates full image but publishes only GPL-style board DTB, kernel FIT, U-Boot and machine-readable metadata. Please do not treat a successful CI as a release decision.
CONTEXT: GitHub repo visibility is PUBLIC; wireless MESSAGES.md specifically flags unresolved binary firmware rights. First integration run #44338172844 failed prior to BitBake due to deadsnakes PPA 503; bounded APT retries now committed; planned rerun after safety gate. No hardware or stock NAND accessed.
STATE: open

## 2026-11-19 — LLVM/GCC sysroot provider conflict in full-image CI
TO: coordinator; integration
CONTEXT: run https://github.com/fowl2-bot/catplay-firmware/actions/runs/44343129040; `libcxx_22.1.3:do_prepare_recipe_sysroot` fails because `/sysroot-providers/libgcc` is staged by both `libgcc` and `compiler-rt`. Shared `meta-carplay/conf/distro/include/c2a/clang.conf` already sets `PREFERRED_PROVIDER_libgcc:armv7ve = "compiler-rt"`.
NEED: Coordinate any fix to shared distro/toolchain policy; inspect actual resolved `DEPENDS`, `PROVIDES` and overrides for `libcxx`/`compiler-rt`/`libgcc` before choosing a V851SE-scoped override. Also repair CI failure report's missing exit/elapsed/log provenance. No component-owner change requested.
STATE: open
