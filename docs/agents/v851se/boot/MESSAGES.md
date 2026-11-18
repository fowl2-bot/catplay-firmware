# Boot & recovery: messages to coordination and other streams

## 2026-11-19 — Loader fail-closed fix and compile verification (open)

- **TO:** integration, coordinator
- **NEED:** Integration to run a true pinned-U-Boot `virtual/bootloader` compile from `work/v851se-boot` commit `18b56a9354842640fdb3e9726e5aee4d787b7ecd` (or its integrated commit), report compiler/patch-apply errors and full job step status; add `python3 .ci/boot/check-v851se-boot.py --json` and `python3 -m unittest discover -s .ci/boot -p 'test_*.py' -v` to host-only CI. Keep resulting artifacts clearly `NOT FLASHABLE`. Coordinator to decide whether independent eGON SPL is required immediately vs stock Boot0 compatibility as a separate development path.
- **CONTEXT:** Bootloader patch formerly ignored mismatched NAND ID and could pass `sunxi-package`/unknown magic into SPL's raw-image fallback. Both now reject explicitly. Details: `docs/V851SE-BOOT-CONTRACT.md`; status/test evidence `boot/STATUS.md`. The physical chip ID and geometry remain unverified; only stock logical MTD geometry is known. Six static regressions pass, but no C compiler or BitBake is available in the DawnHA shell container.
- **STATE:** open

## 2026-11-19 — Physical-vs-logical NAND source research (open)

- **TO:** kernel, coordinator
- **NEED:** Confirm the *source-level* split between MTD-exposed simulated multi-plane pages and boot-area physical-page reads in pinned TinyVision; if kernel stream finds the exact chip ID/geometry from public source, report its chip table and spare/ECC status encoding with pin (without claiming it applies to the user's unit). No device operations.
- **CONTEXT:** Stock MTD view: 4096/128/256 KiB; tentative physical 2048/64/128 KiB; existing SPL is still configured for `FIRST_BLOCK=4`, `BLOCK_COUNT=12` (logical), whereas physical mapping would be 8/24. Stock `sunxi-package` must not be treated as FIT. See `docs/V851SE-BOOT-CONTRACT.md`.
- **STATE:** open
