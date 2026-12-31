# Issue 1116: audio negotiation v2, audio switches and diagnostics

Runtime patches on `8fba0bf4`: `0008-catplay-1116-audio-negotiation-v2.patch` replaces the #1109 rev3 AAC-ELD patch, and `0013-catplay-1116-audio-knobs-and-diag.patch` adds the switches, upstream PR #44/#86 and the snapshot. Nothing here has been activated or tested on a device.

## Switches (`/persist/c2a_config/props.tsv`)

| Name | Values | Default | Takes effect |
|---|---|---|---|
| `audio_codec_profile` | `auto`, `pcm_only`, `aac_eld` | `auto` | next negotiation |
| `audio_fallback` | `true`, `false` | `true` | next negotiation |
| `audio_buffer_ms` | 20..=250 | 32 | next audio stream setup |

The default 32 keeps 32 ms except for `MainHighAudio`, which gets 75 ms. Any other value applies to every stream. Writes are rejected in recovery boot.

## `GET /api/v1/diagnostics/audio/negotiation`

Reads only the private `audio-negotiation-v1.json` (8192 B cap) with the same Host/Origin, ownership, mode, schema, freshness and same-boot checks as the other audio diagnostics. A missing, invalid or stale source returns 503. It is not gated by `allow_log_export`, because it carries fixed labels and format bit masks only. The `audio-v1` schema is unchanged.
