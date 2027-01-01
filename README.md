# Yocto layer for CatPlay (Carplay2Air)

> **Fork Status Board (`fowl2-bot/catplay-firmware`, default branch `port/v851se-i2c`)**
>
> Upstream `master` (`catplay-labs/catplay-firmware` mirror) is kept untouched for clean syncs. Active V851SE port work lives on **`port/v851se-i2c`**. Companion runtime repo: [`fowl2-bot/catplay` (`main`)](https://github.com/fowl2-bot/catplay).
>
> | Item | Status | Notes |
> | --- | --- | --- |
> | **Latest verified offline build** | `e4b7f222` (`BITBAKE_RC=0`) | FIT `12,780,419 B` (`3.81 MiB` headroom in 16 MiB `fit_a`/`fit_b`); `admin-Bj9XGFjZ.js` manifest `ef4f99de…` |
> | **Current branch head** | `f09e98be` | Adds `GET/POST /api/v1/phones/control` and `PUT /api/v1/device/name` (recovery-blocked; next build pending) |
> | **Runtime switches (`props.tsv`)** | 14 switches | Original 8 + `audio_codec_profile`, `audio_fallback`, `audio_buffer_ms`, `music_low_latency`, `music_low_latency_target_ms`, `music_adaptive_queue` (all write-blocked in recovery) |
> | **Audio diagnostics** | Implemented | `/api/v1/diagnostics/audio/negotiation` (8192 B cap, GET-only, frozen `audio-v1` untouched) |
> | **Audio negotiation v2** | Patch `0008` + `0013` | Upstream `catplay-ios-audio-negotiation-v2.patch`, PR #44 (75 ms `MainHighAudio`), PR #86 (RTP PLC clamp) |
> | **Safety** | Recovery & read-only checks | `mtd0` (`boot0`) and `mtd2` (`secure_storage`) are never written, erased, overlapped or dumped |
>
> **Upstreaming Size Breakdown** (`98749b76..f09e98be`, 261 commits)
> - **Core V851SE BSP (upstreamable):** `meta-sunxi` (19 files, `+1,909/−231`) + `meta-carplay` (14 files, `+648/−186`) ≈ **33 files / ~2.5k lines**
> - **Fork-only / separate:** `tools/` (586 files, bench/flash scripts), `meta-catplay/` patches `0001`–`0013`, `meta-carlinkit/` WebUI bundle, internal `.ci/`/`docs/` receipts

Current verified status and evidence boundaries: [STATUS.md](STATUS.md).

Yocto version: scarthgap  
Depdendencies:  
- meta-clang@scarthgap
- meta-freescale@scarthgap
- meta-openembedded@scarthgap
- openembedded-core@scarthgap
- bitbake@yocto-5.0.10

## V851SE Yunlian port and reference sources

Before adding diagnostics or porting the board, consult the [pinned vendor BSP / prior-art source lock](docs/V851SE-REFERENCE-LOCK.md), [research inventory](docs/V851SE-BSP-PRIOR-ART.md), [backup/recovery safety gate](docs/V851SE-BACKUP-RECOVERY.md), and [19 November offline follow-up](docs/V851SE-OFFLINE-RESEARCH-2026-11-19.md). The V851SE experimental port is **build-only**: flashing and NAND writes are not authorised.

## V851SE parallel port streams

Five build-only workstreams and their Git mailbox protocol: [coordination and handoffs](docs/agents/v851se/COORDINATION.md). Work branches are intentionally independent; do not merge full upstream reference trees or attempt device operations.

## Flashing tools

Run the flasher scripts with `pipx run wizard.py` (or `uv run wizard.py`). Dependencies are installed automatically. See `docs/` for device guides.
