# Offline, Default-Off A/B WebUI Firmware Update (OTA)

Status: offline design + engine/route contract in `carlinkit-otalib`. No device
flashing, reboot, or live MTD write is performed by default or by tests.

## Scope and safety boundary

- Target layout: V851SE NAND `fit_a` and `fit_b`, each **16 MiB** (`SLOT_SIZE`).
- `ota_write_enabled` (`props.tsv`, default `false`) is the explicit live-write
  capability flag. It is **local provisioning only**: `PUT
  /prop/ota_write_enabled` is refused with `403 {"error":"forbidden"}` and the
  property store rejects web writes to it, so it can only be set by local
  device configuration/provisioning (not by any HTTP client on the LAN).
  While false, `POST /api/v1/firmware/update` returns
  `503 {"error":"ota_disabled"}` from parsed headers alone, before the body
  buffer is grown, before the upload deadline is extended, and without parsing
  the image or touching flash.
- All flash access goes through the injectable `ota_ab::FlashBackend` trait.
  Unit tests use the in-memory `FakeFlashBackend`; production uses
  `MtdFlashBackend` only after the flag and all validation checks pass.
- The web server never reboots. A successful write ends in `PendingReboot` and
  returns `202 Accepted`; confirmation/rollback is driven separately by boot
  evidence/control. **`PendingReboot` and `boot_attempts` are in-memory state
  only** until bootloader confirmation/rollback hooks land: `202
  {"status":"pending_reboot"}` means a slot was written and verified, not that
  the slot has been activated or booted.
- `GET /api/v1/firmware` remains read-only and unchanged.

## Manifest and integrity contract

**Integrity only, unsigned:** the SHA-256 digest is supplied by the same
request as the image and is not signed. Until a device/firmware signing key and
signature verification are added, the image gate is integrity against
corruption/transit mismatch only; the real trust boundary is the local
Host/Origin/action/capability gate plus local-only `ota_write_enabled`
provisioning.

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
   If the running `/etc/version` is missing/unparseable (`current_version ==
   None`), the check **fails closed** and also requires explicit
   `allow_downgrade: true`. Version components are compared as `u64` so the
   14-digit build-timestamp `/etc/version` values do not overflow.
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

`MtdFlashBackend` finds the `fit_a`/`fit_b` partition from `/proc/mtd` and
skips bad erase blocks (chosen by per-block bad-block query), writing the image
contiguously over good blocks only. The MTD ioctl constants in `ota_ab.rs` use
the Linux asm-generic/ARM encoding; MIPS O32 encodes direction/size
differently, so on an incompatible ABI the backend fails closed at
`MEMGETINFO`/ioctl before any erase/write. Re-derive/gate the constants before
enabling on such a target.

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
- OTA route context available and `Content-Type` octet-stream/firmware plus
  the `X-CatPlay-Firmware-Manifest` header present.

All of these header-only gates run in `read_request_vec` **immediately after
HTTP header parsing** and before resizing/allocating the body buffer or
extending the 60 s upload deadline. Unauthorized (`403`), disabled (`503`),
wrong-media-type (`415`), and missing-manifest (`400`) requests are answered
without reading or allocating the body.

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
listener gives an authorized, enabled `POST /api/v1/firmware/update` upload a
separate 60 s read deadline while normal requests keep the 3 s deadline; the
deadline is extended only after all header gates pass.

## Remaining activation prerequisites

The engine models boot confirmation/rollback transitions, but the current
U-Boot `catplay_ab_boot` helper only tries `fit_a` then `fit_b`; it has no
verified persistent slot-selection/boot-attempt handoff. Enabling live WebUI
flashing therefore still requires a verified bootloader/persistent-state
contract and on-device NAND acceptance. This change keeps the live path
default-off and does not reboot or claim recovery-grade activation. In
particular, before enabling live OTA:

- Confirm the U-Boot 0065 slot-fallback patch reads `fit_a`/`fit_b` with the
  **same bad-block skipping** that `MtdFlashBackend` applies when writing the
  image contiguously over good blocks; otherwise the bootloader and writer can
  disagree on block offsets. This is not yet confirmed.
- Add persistent boot-attempt/confirmation state and bootloader rollback hooks;
  until then `202 pending_reboot` is only an in-memory state marker, not an
  activated/confirmed slot.
- Add firmware signing (or otherwise accept the documented integrity-only
  boundary) before treating the uploaded image as trusted.

## Tests

`cargo test --lib --offline ota_ab` covers:

- valid FIT writes to `fit_b` when `fit_a` is active and vice versa
- active slot never overwritten (both directions + fake and production
  `MtdFlashBackend` direct refusal)
- SHA mismatch, bad FIT magic/header, oversized (>16 MiB), truncated, wrong
  board, wrong schema, anti-downgrade reject/override, unknown-version
  fail-closed, 14-digit timestamp comparison
- `PendingReboot -> Confirmed` and failed-boot rollback/attempt limit
- `/proc/mtd` slot parsing fixtures and bad-block skipping/selection fixtures
- route disabled (`503 ota_disabled`), non-POST/unauthorized rejection, enabled
  inactive-slot write, busy rejection, wrong-board and downgrade responses

`cargo test --lib --offline web` additionally covers direct `read_request_vec`
gates (disabled zero-body-allocation rejection, unauthorized `403`, oversize
`413`, trailing bytes, deadline extension only for authorized enabled uploads)
and that `PUT /prop/ota_write_enabled` is refused while the update route stays
`503 ota_disabled`.
