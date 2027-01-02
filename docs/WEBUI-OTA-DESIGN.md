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
- The web server never reboots by default. A successful write ends in
  `PendingReboot` and returns `202 Accepted`; confirmation/rollback is driven
  separately by boot evidence/control. `POST /api/v1/firmware/reboot` exists
  behind the injectable `RebootBackend` trait, whose default runtime backend
  fails closed (`503 {"error":"reboot_unavailable"}`) with no syscall. Live
  reboot requires explicit local provisioning and healthy-boot confirmation
  (see below). **`PendingReboot` and `boot_attempts` remain in-memory engine
  state** until the persistent `BootSlotState` control block is wired into
  U-Boot and runtime provisioning: `202 {"status":"pending_reboot"}` means a
  slot was written and verified, not that the slot has been activated or
  booted.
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
- exact same-origin plaintext `Origin` (`http://<host>`; `https://` and foreign
  origins are rejected)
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

## Read-only status route

`GET /api/v1/firmware/update/status` reports the bounded current update state
without touching flash or rebooting.

- Method is `GET` only; any other method returns `405
  {"error":"method_not_allowed"}` with `Allow: GET`.
- Reachable only through the `LocalDiagnostics` listener/context with the
  existing peer, local-`Host` and same-origin (`http://<host>`, optional on a
  GET) checks. Missing context, wrong peer, wrong `Host` or foreign/`https`
  `Origin` returns `403 {"error":"forbidden"}`.
- The body is a single bounded JSON object with fixed field names and static
  enum/error values only (never paths, raw bytes, manifest content or secrets):

```json
{"state":"idle","ota_enabled":false,"active_slot":"fit_a","target_slot":"fit_b","boot_attempts":0,"error":null}
```

| Field | Values |
| --- | --- |
| `state` | `idle`, `uploading`, `verifying`, `writing_inactive`, `pending_reboot`, `confirmed`, `rolled_back`, `failed` |
| `ota_enabled` | boolean live value of `ota_write_enabled` (default `false`) |
| `active_slot` | `fit_a`, `fit_b` or `null` when active-slot evidence is unavailable |
| `target_slot` | `fit_a`, `fit_b` or `null` (inactive target / pending update slot) |
| `boot_attempts` | `0..=3` from the current `PendingReboot` state (`0` otherwise) |
| `error` | `null` or the last safe static `OtaError::code()` (for example `hash_mismatch`, `active_slot_unknown`) |

Reading status is allowed while `ota_write_enabled` is `false`; `ota_enabled`
merely reports the capability. Reading status never writes a slot or requests
a reboot.

## Reboot action route

`POST /api/v1/firmware/reboot` requests activation of a verified pending
update. It is strictly gated in this order:

1. Method must be `POST` (`405` + `Allow: POST` otherwise).
2. Local management `Host` (`is_local_management_host`, exact `req.host`),
   exact same-origin plaintext `Origin` (`http://<host>`), and
   `X-CatPlay-Action: 1`; failure returns `403 {"error":"forbidden"}`.
3. `ota_write_enabled=true`, otherwise `503 {"error":"ota_disabled"}`.
4. Current `OtaState` must be `PendingReboot`, otherwise
   `409 {"error":"no_pending_update"}`.
5. The backend is invoked through the `RebootBackend` trait. The shipped
   default `DisabledRebootBackend` has no syscall and always fails with
   `503 {"error":"reboot_unavailable"}`. Unit tests inject a fake backend and
   assert the call count; no real reboot occurs in tests or the default
   runtime. A successful fake/reference backend returns `202
   {"status":"reboot_requested"}` while the engine stays `PendingReboot` until
   healthy-boot confirmation.

**Live reboot requires explicit provisioning and healthy-boot confirmation.**
`ota_write_enabled` alone never enables reboot. Before a platform
`RebootBackend` is wired on a device, the device must be explicitly
provisioned with persistent A/B `BootSlotState` and U-Boot selection/attempt
accounting (below), plus a verified healthy-boot confirmation path that
commits the pending slot or falls back to the active slot after three failed
attempts. Until then the backend remains disabled and the action fails closed
with `503 reboot_unavailable`.

## Persistent A/B boot-slot state and U-Boot contract

`ota_ab::BootSlotState` defines the offline-tested persistent control block
shared by userspace and U-Boot. It is never read or written to NAND by the
default web runtime or tests; it is a fixed-size, CRC32-checked wire contract.

### Fixed 16-byte record

| Offset | Size | Field |
|---:|---:|---|
| 0 | 4 | magic ASCII `C2AB` |
| 4 | 1 | version `1` |
| 5 | 1 | flags: bit0 `confirmed`, bits1..2 active slot (`0=A`, `1=B`), bits3..4 pending slot (`0=none`, `1=A`, `2=B`), bits5..7 zero |
| 6 | 1 | `boot_attempts_remaining` (`0..=3`) |
| 7 | 1 | reserved zero |
| 8 | 4 | `generation`, little-endian `u32` |
| 12 | 4 | CRC32 (IEEE/zlib, same as U-Boot `crc32(0, ...)`) over bytes `0..12`, little-endian `u32` |

`BootSlotState::serialize` emits this fixed record and recomputes the CRC.
`BootSlotState::parse_checked` strictly validates length, magic, version,
reserved/flags, slot consistency and CRC; `BootSlotState::parse` is the boot
path fail-safe parser: any missing/truncated/corrupt or inconsistent record
returns the deterministic `fit_a` state (`active_slot=fit_a`, `pending_slot=
none`, `boot_attempts_remaining=0`). A record whose pending slot equals the
active slot is rejected/fails safe so the active slot cannot be overwritten.

Transition helpers are atomic single-record updates:

- `mark_pending(slot)` sets `pending_slot = Some(slot)`,
  `boot_attempts_remaining = 3`, `confirmed = false`, increments `generation`
  and recomputes `crc32`. Marking the currently active slot is rejected
  (`ActiveSlotTarget`) — active-slot overwrite protection.
- `consume_attempt()` selects `pending_slot` and decrements
  `boot_attempts_remaining` while attempts remain. When attempts reach zero,
  the next selection clears `pending_slot`, confirms the known-good
  `active_slot`, increments `generation`, and returns `active_slot` (automatic
  fallback after three failed pending boots).
- `confirm_boot(running_slot)` promotes a matching pending slot to
  `active_slot`, clears `pending_slot`, zeroes attempts, sets `confirmed =
  true`, increments `generation` and recomputes `crc32`. Confirming a slot
  that is neither the active nor the pending slot is rejected
  (`SlotMismatch`).

### Minimal U-Boot integration contract

Existing patch
[`0065-sunxi-ab-fit-slot-fallback.patch`](../meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/0065-sunxi-ab-fit-slot-fallback.patch)
defines `catplay_ab_boot` / `sunxi_ab_boot_run`, tries `fit_a` then `fit_b`,
and stamps `c2a.boot_slot=fit_a|fit_b`, `c2a.boot_fallback=0|1` and
`c2a.image_integrity=verified` into bootargs. Patch
[`0067-sunxi-ab-boot-fel-guard.patch`](../meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/0067-sunxi-ab-boot-fel-guard.patch)
makes the slot read walk MTD directly with bad-block skipping matching
`MtdFlashBackend::select_good_blocks` (and adds the watchdog/FEL guard). Neither
patch reads or writes a persistent boot control block today, and this change
does not modify either patch or the unverified BitBake U-Boot build.

The minimal future U-Boot delta layered after 0067 is:

1. Reserve a small, erase-block-aligned, redundant control area (two copies of
   the 16-byte record) outside `fit_a`, `fit_b`, `uboot`, `boot0` and
   `persist`. The partition map has no spare region today, so adding the exact
   physical region/`boot_state` partition is a separate layout change that
   must be verified before flashing; no runtime or test writes it now.
2. At `catplay_ab_boot` entry, read both copies, select the valid copy with the
   highest `generation`, and call the fail-safe parser rules above. Corrupt or
   missing state selects `fit_a` (`active_slot=fit_a`, no pending).
3. Selection: if `pending_slot` is present and `boot_attempts_remaining > 0`,
   choose the pending slot and durably write the decremented record before
   booting it; if attempts are already 0, choose `active_slot`, clear the
   pending slot and durably write the confirmed fallback. Without a pending
   slot choose `active_slot`. Write the updated record to the *inactive* copy
   (erase/write/read-verify) so a power cut leaves one valid generation.
4. Keep the existing 0065/0067 `catplay_ab_boot` fallback safety: pass the
   selected slot through `sunxi_ab_mark_boot_slot`/bootargs so Linux sees the
   exact slot actually attempted, preserve bad-block-skipping MTD reads, and
   still try the other slot / FEL recovery if the selected FIT is unreadable.
   On double failure the existing watchdog/FEL guard remains the last resort.
5. Userspace confirmation: after fresh healthy-boot evidence, the OTA runtime
   writes `confirm_boot(running_slot)` via the same atomic inactive-copy
   protocol. All three failed-pending-boot cycles leave `boot_attempts_
   remaining=0` and automatically fall back to `active_slot` (`fit_a` after a
   corrupt control block). Until this persistence + U-Boot selection are
   verified on device, `POST /api/v1/firmware/reboot` keeps the disabled
   backend and `ota_write_enabled` stays default-off.

## Remaining activation prerequisites

The engine and `BootSlotState` model boot confirmation/rollback transitions,
but the current U-Boot `catplay_ab_boot` helper only tries `fit_a` then `fit_b`;
it has no persistent slot-selection/boot-attempt handoff. Enabling live WebUI
flashing or reboot therefore still requires on-device NAND acceptance and the
provisioned U-Boot/runtime contract above. This change keeps the live path
default-off, never reboots from the default runtime, and does not claim
recovery-grade activation. In particular, before enabling live OTA:

- Complete the U-Boot persistent control-block selection/attempt contract and
  verified physical control-area layout after 0065/0067 (0067 now uses direct
  MTD reads with bad-block skipping matching `MtdFlashBackend`, but persistent
  state is still unprovisioned). Until then `202 pending_reboot` is only an
  in-memory state marker, not an activated/confirmed slot.
- Explicitly provision a real `RebootBackend` only with healthy-boot
  confirmation and fallback verification; the default backend stays disabled.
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
- `BootSlotState` 16-byte serialize/parse round-trip, CRC32 corruption
  fail-safe to `fit_a`, normal A->B attempt/confirm, failed B boot x3 automatic
  fallback to A, and active-slot overwrite protection
- `/proc/mtd` slot parsing fixtures and bad-block skipping/selection fixtures
- route disabled (`503 ota_disabled`), non-POST/unauthorized rejection, enabled
  inactive-slot write, busy rejection, wrong-board and downgrade responses
- `GET /api/v1/firmware/update/status` method/origin/Host/context gates and
  bounded idle/pending/failed JSON
- `POST /api/v1/firmware/reboot` strict gates (`403`, `503 ota_disabled`,
  `409 no_pending_update`, default disabled backend, fake backend success/fail)

`cargo test --lib --offline web` additionally covers direct `read_request_vec`
gates (disabled zero-body-allocation rejection, unauthorized `403`, oversize
`413`, trailing bytes, deadline extension only for authorized enabled uploads)
and that `PUT /prop/ota_write_enabled` is refused while the update route stays
`503 ota_disabled`.
