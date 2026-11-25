# ISSUE270 — reviewed dashboard freshness repin

Exact published dashboard 3d576436a6d1d292fd7431c6aad345e974313e8b (approved
265/266/267) archived into private scratch, not copied from mutable dist.
Lockfile matches prior installed dependencies (SHA256
212833a99db885ae80e99b77bcccc67941cd01c26baa2b2d0968c29a599b4ad8).
Copied installed node_modules into scratch; Node 22.21.1; two builds and
asset verification produce byte-identical output. This is not a clean npm
dependency reinstall. Six variants: 172773 B total (+2158 B), identity
113182 B, Brotli 27738 B, gzip 31853 B; existing >24 KiB Brotli warning
retained. Manifest SHA256 9bfb0958cdec9681c44a71bdb42b4b5c1618f3e25ba8e9bccee4cf7ba4a27531.
Independent Node zlib round-trip/SHA validation and four Python asset
provenance checks pass; native Rust web suite passes, including actual
TCP production handler tests. Runtime pin fc2072b unchanged. Recipe,
Rust allowlist, embedded assets and source pin updated together.

Dashboard owner already verified these exact frontend bytes with
87d4acc production listener in a loopback test-only asset overlay;
this commit embeds those assets. Request separate exact-commit browser
acceptance without an asset overlay. No actual target build, Safari,
TLS, AP activation or hardware operation.
