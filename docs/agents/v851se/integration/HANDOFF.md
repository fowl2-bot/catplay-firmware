# Stream 5: V851SE full-image integration and reproducible CI (offline)

Branch: work/v851se-integration. Coordinator: port/v851se-i2c and docs/agents/v851se/COORDINATION.md.
**No dongle access, flashable releases, or pretending that a green DT smoke test proves full firmware.**

## First reading
- docs/V851SE-YUNLIAN-PORT.md; docs/V851SE-OFFLINE-RESEARCH-2026-11-19.md; docs/V851SE-BACKUP-RECOVERY.md.
- .github/workflows/yocto-baseline.yml and v851se-static.yml; .ci/build-fw.py; current machine meta-sunxi/conf/machine/v851se-yunlian.conf, which intentionally does NOT inherit the other PCB's flash NAND partition/OTA layout.
- Existing images, recipes and definitions in meta-sunxi, meta-carplay, meta-catplay and meta-carlinkit-mini; reuse current build tooling.

## Own
- CI workflows .github/workflows/**, generic .ci build/image/cache scripts, new integration-only Yocto include/recipe/manifest files, docs/V851SE-INTEGRATION-*.
- integration/STATUS.md and integration/MESSAGES.md.
- Do not edit kernel-owned V851SE machine/DTS or boot/wireless/runtime component recipes without a scoped request to their owners.

## Do
1. Establish a **genuine reproducible full V851SE firmware image build** using the existing Yocto toolchain and MACHINE=v851se-yunlian. Determine the actual image target from existing recipes, not from a guessed or unrelated board. If the build fails, capture exact recipe, error and missing dependency.
2. Make CI run in an isolated build context with reliable exit code and explicit cached vs cold behavior. Avoid needless cache/infrastructure churn. Verify compiled kernel, DT, radio/runtime packages and image all belong to this board.
3. Generate build-only artifact manifest: upstream source revs, image/recipe settings, SHA-256, size, warnings and **NOT FLASHABLE / NO VERIFIED RECOVERY**. Never package or upload private stock NAND, secrets or vendor-only backups.
4. Send each failing component build to its owner with reproduction. Test proposed integration through disposable branches/worktrees; **do not merge others' work to the main port branch**.

## First deliverable
A CI run that truly attempts the full experimental V851SE image, with result, timings/provenance, artifact manifest or precise missing-recipe report. Follow with the minimal CI improvements needed for fast subsequent builds.

## Excluded
Fixing U-Boot, kernel, Wi-Fi drivers or CatPlay protocol internals. No publishing installable releases or making a new flash layout.
