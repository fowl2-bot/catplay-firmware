# Offline, Default-Off A/B WebUI Firmware Update (OTA)

Status: offline design + engine/route contract in `carlinkit-otalib`. No device
flashing, reboot, or live MTD write is performed by default or by tests.

## Scope and safety boundary

- Target layout: V851SE NAND `fit_a` and `fit_b`, each **16 MiB** (`SLOT_SIZE`).
- `ota_write_enabled` (`props.tsv`, default `false`) is the explicit live-write
  capability flag. While false, `POST /api/v1/firmware/update` returns
  `503 {"error":"ota_disabled"}` without parsing the image or touching flash.
- All flash access goes through the injectable `ota_ab::FlashBackend` trait.
  Unit tests use the in-memory `FakeFlashBackend`; production uses
  `MtdFlashBackend` only after the flag and all validation checks pass.
- The web server never reboots. A successful write ends in `PendingReboot` and
  returns `202 Accepted`; confirmation/rollback is driven separately by boot
  evidence/control.
- `GET /api/v1/firmware` remains read-only and unchanged.

## Manifest and integrity contract

`POST /api/v1/firmware/update` takes the raw FIT image as the body
(`Content-Type: application/octet-stream` or `application/firmware`, bounded to
`16 MiB`) plus one bounded JSON header:

```
X-CatPlay-Firmware-Manifest: {"schema_version":1,"board":"catplay,v851se-yunlian","version":"2026.12.31","sha256":"<64 lowercase/uppercase hex>","allow_downgrade":false}
```

Validation runs completely in RAM before the inactive slot is written:

1. `schema_version == 1`, valid `board` (`catplay,v851se-yunlian`), valid
   `version` label, well-formed 64-hex `sha256`.
2. Anti-downgrade: if the running version is newer than the manifest version,
   reject unless `allow_downgrade == true` (`409
   {"error":"downgrade_requires_override","warning":"allow_downgrade_required"}`).
3. Upload length `<= 16 MiB`; body length `>= 40`-byte FIT header.
4. FIT magic `0xD00DFEED` (big-endian bytes `d0 0d fe ed`), FIT header
   `totalsize` between 40 bytes and 16 MiB.
5. Body is not truncated relative to `totalsize` (`len >= totalsize`).
6. Exact SHA-256 of the uploaded bytes matches the manifest `sha256`.

Oversized, truncated, wrong-magic, wrong-board, bad-schema, downgrade, or
hash-mismatched uploads transition to `Failed` and leave the inactive slot
untouched.

## Target slot safety

`FlashBackend::active_slot()` reports the running slot (production reads exactly
one `c2a.boot_slot=fit_a|fit_b` token from `/proc/cmdline`; missing, duplicate or
malformed evidence fails closed). The engine computes `target = active.other()`
and re-checks `target != active` immediately before calling
`FlashBackend::write_slot(target, image)`. The production backend repeats the
active-slot check and also rejects a direct attempt on the active slot.
Never writes to the running slot.

## State machine

```
Idle -> Uploading -> Verifying -> WritingInactive { slot }
     -> PendingReboot { slot, boot_attempts: 0 }
     -> Confirmed { slot }            (healthy boot on the new slot)
     -> RolledBack                    (failed boot / attempt limit)
     -> Failed                        (any validation or backend error)
```

- A second upload while `Uploading`/`Verifying`/`WritingInactive`/`PendingReboot`
  is rejected (`409 {"error":"ota_busy"}`).
- `PendingReboot` can be confirmed only for the pending slot; a failed boot
  rolls back immediately (and `record_boot_attempt` rolls back after
  `MAX_BOOT_ATTEMPTS = 3`).
- Validation/backend failures set `Failed`; a subsequent valid upload may start
  again from `Idle`.

## HTTP route gates and responses

`POST /api/v1/firmware/update` uses the same local write gates as existing
action/identifier POSTs:

- local management `Host` only (`is_local_management_host`, exact `req.host`)
- exact same-origin `Origin` (`http://<host>` or `https://<host>`)
- `X-CatPlay-Action: 1`
- `ota_write_enabled == true` (otherwise `503 {"error":"ota_disabled"}`)

Responses:

| Condition | Status | Body |
| --- | --- | --- |
| Non-POST | `405` | `{"error":"method_not_allowed"}` + `Allow: POST` |
| Missing/wrong local gate | `403` | `{"error":"forbidden"}` |
| Capability off | `503` | `{"error":"ota_disabled"}` |
| Wrong content type | `415` | `{"error":"unsupported_media_type"}` |
| Bad/missing manifest, FIT, board, schema, sha, truncation | `400` | `{"error":"..."}` |
| Downgrade without override | `409` | `{"error":"downgrade_requires_override","warning":"allow_downgrade_required"}` |
| Upload/busy/state | `413`/`409` | `{"error":"..."}` |
| Valid upload written to inactive slot | `202` | `{"status":"pending_reboot","slot":"fit_b","boot_attempts":0}` |
| Backend/active-slot unavailable | `503` | `{"error":"..."}` |

Request body read is bounded to the 16 MiB slot size; oversized `Content-Length`
is rejected before reading the body (`413` over the live listener). The web
listener gives a `POST /api/v1/firmware/update` upload a separate 60 s read
deadline while normal requests keep the 3 s deadline.

## Remaining activation prerequisites

The engine models boot confirmation/rollback transitions, but the current
U-Boot `catplay_ab_boot` helper only tries `fit_a` then `fit_b`; it has no
verified persistent slot-selection/boot-attempt handoff. Enabling live WebUI
flashing therefore still requires a verified bootloader/persistent-state
contract and on-device NAND acceptance. This change keeps the live path
default-off and does not reboot or claim recovery-grade activation.

## Tests

`cargo test --lib --offline ota_ab` covers:

- valid FIT writes to `fit_b` when `fit_a` is active and vice versa
- active slot never overwritten (both directions + direct backend refusal)
- SHA mismatch, bad FIT magic/header, oversized (>16 MiB), truncated, wrong
  board, wrong schema, anti-downgrade reject/override
- `PendingReboot -> Confirmed` and failed-boot rollback/attempt limit
- route disabled (`503 ota_disabled`), non-POST/unauthorized rejection, enabled
  inactive-slot write, busy rejection, wrong-board and downgrade responses
