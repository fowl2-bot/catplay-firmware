# #1165: idle clip preview and head-unit inventory

Recipe patches on runtime pin `8fba0bf4`, applied after 0023 with zero fuzz.

- `0024`: CatPlay PR 998 (#1149, `97368552`). Off unless both
  `CATPLAY_NATIVE_DASHBOARD=1` and `CATPLAY_IDLE_CLIPS_DIR` are set. The
  persisted `native_dashboard` switch alone does not load clips. The upstream
  README status hunk is omitted. No clips are packaged.
- `0025`: CatPlay PR 999 and 1000 (#1162 `e54566b0`, #1163 `79299748`).
  Writes `<persist_dir>/headunit_inventory/<sha256>.json` once per distinct
  capability set, keeps 10 entries of at most 64 KiB each.

Host tests only; not built with BitBake or run on a device.
