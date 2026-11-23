# ISSUE-84 — immutable Vite+ dashboard inside existing firmware WebServer

**2026-11-23 ~13:39 AEDT. Host-compiled source / offline acceptance only. No device service, deploy, new listener, AP change, credentials, target ARM image or firmware release.** Owner: `carplay.v851se.integration`, disposable branch `test/v851se-20261121-reviewed`.

## Provenance and exact assets

Read-only dashboard source: CatPlay `work/catplay-dashboard@2aef107b3dd56de6b8740b620a14a12edc7343cb` (ISSUE-119). This branch's already-built, ignored `docs/dashboard/dist` was the source of six small immutable, precompressed assets. The integration worker **verified each byte length and SHA-256 from the dashboard `dist/asset-manifest.json`, independently decompressed Brotli and gzip with Node 22 zlib, then copied exactly those six files plus their manifest** into its *own* `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/web/assets/`. The dashboard repo/checkout, Node dependency tree and git history were never modified by integration. No React/Vue or runtime frontend framework was introduced; production HTML loads one externally bundled hashed vanilla-JS module.

| Asset | Identity | Brotli quality 11 | gzip level 9 |
| --- | ---: | ---: | ---: |
| `/admin.html` | 8,335 B | 2,324 B | 2,883 B |
| `/assets/admin-C3KPgVqj.js` | 18,476 B | 5,690 B | 6,413 B |
| **Total** | **26,811 B** | **8,014 B** | **9,296 B** |

**44,121 bytes total** of all three stored representations, before firmware alignment/runtime ELF overhead. These bytes are embedded at compile time with `include_bytes!` and served from immutable ROM via `Cow::Borrowed`, with **no heap copy of static response bodies, no filesystem serving, no on-device Brotli/gzip/Node/Vite processing**. The status snapshot (`Cow::Owned`) remains bounded at 16 KiB. Actual V851SE RAM/RSS, startup/per-request CPU, flash overhead and swap behaviour are **unmeasured**.

Authoritative file names, MIME, sizes and SHA-256 are in `src/web/assets/asset-manifest.json`. In-repo self-contained `.ci/tests/test_v851se_webui_assets.py` rejects modified/missing/added assets, bad SHA/lengths, gzip drift, nonmatching hashed JS/HTML URL, unsafe runtime filesystem inclusion, and omitted/duplicate Yocto `SRC_URI` entries. A future dashboard refresh **must** update the pinned source commit, immutable bundle bytes, hashed route filename, manifest, recipe, and tests together, with a clean independent hash and gzip/Brotli verification; never silently serve new JS from a mismatched URL.

## Firmware routes and response rules

The *existing* `carlinkit-otalib/src/web/mod.rs` manual `web [port]` server, not a new server, now recognizes only fixed static names:

- `GET /` and `GET /admin.html` → exact Vite+ generated HTML.
- `GET /assets/admin-C3KPgVqj.js` → exact prebuilt bundle. Arbitrary `/assets/*`, `..`, percent-encoding, unknown files and filesystem paths are never exposed.
- `GET /api/v1/status` still returns the strictly validated, redacted and fresh 16-KiB snapshot only when actual same-namespace producer permissions exist; otherwise generic **503**. No extra state is synthesized from missing hardware.
- `GET /props`, `GET /prop/{name}`, and `PUT /prop/{name}` remain **403** regardless of submitted credentials. The Vite+ SPA detects denied settings and displays **Settings locked**. This is deliberate fail-closed policy, **not** a working administrator enrollment system or proof plaintext AP is trustworthy.

One `Accept-Encoding` request header maximum; strict `q=0..1` precision, explicit deny, wildcard and duplicate rejection. Negotiate Brotli when permitted/preferred, otherwise gzip when permitted, otherwise identity (including plain HTTP without `br`). If none is acceptable, generic 406. Exact `Content-Encoding`, fixed MIME, compressed `Content-Length` and `Vary: Accept-Encoding` on static successful replies. HTML `Cache-Control: no-store`; only the content-hashed immutable JS gets one-year immutable caching. API/error responses remain no-store and do not advertise CORS. CSP permits *same-origin* external JS, inline bundled CSS and same-origin status fetch but no inline JS, eval, remote connections, forms or frames. Untrusted filenames are never passed to filesystem access. The prior 8,192-byte request/4,096-byte header/256-byte write limits, numeric local-socket Host verification, 3-second monotonic deadline and 500-ms socket timeouts remain enforced.

**Yocto source-list correction:** The `carlinkit-otalib_git.bb` `SRC_URI` now includes the previously omitted `src/web/status.rs`, newly added `src/web/assets.rs`, manifest and all six exact variant paths. This is only an **offline source list correction**. Successful ARM target recipe fetch/unpack/compile/package, licensing and integration into a usable firmware image remain **unverified**.

## Further CPU/RAM improvement — 13:45 AEDT, same status-v1 JSON wire contract

Independent dashboard ISSUE-122 host development-profile measurements found that the firmware's previous **second dynamic `serde_json::Value` parse** of an already-typed status document alone incurred about **53 allocator calls** per sample (source `docs/dashboard/SERIALIZATION-CPU-RAM-2026-11-23.md` in the dashboard worker). That is **not** a V851SE measurement or whole-request total. Firmware now uses **a single typed `serde_json::from_slice`** pass. A custom no_std `RequiredNullable<T>` tracks JSON-key presence separately from explicit `null` using `#[serde(default)]`, retaining failure for missing **all 16 required nullable fields**, unknown/duplicate nested keys, invalid values and stale times without allocating a second JSON `Value` tree. Added distinct nested-duplicate and all-16 missing-key negatives. Genuine native WebUI and non-test no_std checks pass. Wire status-v1 JSON and filesystem ownership policy are unchanged. **No measured host end-to-end allocator tally or target ARM CPU/RSS is claimed** for this revised parser.

## Producer, privilege and activation blockers

The dashboard engine `c2a/catplay_c2a/src/status_export.rs` contains an **opt-in** file exporter; its constructor/publisher insist that the directory is mode 0700 owned by its **current effective UID**, with 0600 atomic rename files. The firmware reader in `carlinkit-otalib/src/web/status.rs` insists on `/run/catplay` directory owned by **UID 0** and a 0600 regular snapshot with that owner. This handoff works only if producer process is genuinely UID 0, the reader can access the same `/run` mount namespace, directory is present on reviewed volatile storage, clocks and staleness policy match, and explicit publishing occurs at a safe cadence. The actual target process UID, namespace, `/run` tmpfs, producer wiring, telemetry cadence and handling of engine crash have **not** been established. Until then **503 is correct**. Never relax directory ownership checks merely to make a demo work.

`WebServer::new(port)` still binds `INADDR_ANY` **only on explicit/manual invocation**; numeric Host checking is not an interface firewall. Do not autostart or expose it on the CarPlay AP before reviewing listener binding, AP isolation, privacy of read-only status, 64-MiB RAM/CPU budget, target Safari/Mobile UI and crash recovery. Real administrator enrollment, per-device secure transport and Host/Origin/CSRF/typed write enforcement must be built and independently reviewed before unblocking writes. No production secrets are present.

## Actual offline checks and limitations

Rust 1.100/Cargo 1.100 native `cargo test --offline --locked -j1 --lib web::` validates the real existing server and immutable routes, q-values, socketpair exact compressed headers/body and CSP, and unchanged forbidden properties. The native `cargo check --offline --locked -j1 --lib` verifies the non-test **no_std** library. Whole native `--lib` suite excludes exactly two pre-existing unavailable source fixtures `src/test.wic` and `/tmp/ota.bin`; all other cases pass. The self-contained Python provenance fixture validates all six files, and separate trusted Node 22 zlib verified both Brotli and gzip decompress exactly to identity and all six SHA-256s. Full pinned V851SE host acceptance covers broader firmware/boot regressions. Test executions and exact evidence are recorded in the Rhizome attempt, not assumed from this document.

**No target ARM binary, Yocto package split, on-device HTTP/RAM/flash/UI test, EROFS/UBI/FIT root mapping or recovery validation.** ISSUE-84 remains partial/READY after lease release, ISSUE-87 authentic gadget Yocto package gate remains independent and ISSUE-5 boot/release remains blocked. No shared kernel/USB/engine/dashboard branch, staging, GitHub remote, hardware, network association or automation modified.
