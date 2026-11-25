# ISSUE-264: explicit local read-only diagnostics

The existing manual `web [port]` listener remains unchanged in scope: no
optional DeviceToolsContext, private identifier disclosure, actions or admin
authority. The new explicit `web [port] --local-diagnostics` mode binds the
known CarPlay AP IPv4 address 192.168.50.2 AND wlan0 via SO_BINDTODEVICE.
Failure to bind either is fatal; there is no wildcard fallback. This mode
replaces the existing listener for that invocation, not a second service.
No boot scripts or service defaults are changed.

The accepted TCP socket must have the exact local address and a peer on
192.168.50.1..254, excluding the device itself. Host must be the numeric
local socket address and port; a supplied Origin must match the exact HTTP
origin. This prevents arbitrary Host/DNS-rebinding and cross-origin reads
but is NOT authentication: any reachable AP peer may read these redacted
diagnostics over plaintext. No CORS, TLS, credentials or privileged write
authority are introduced. Only ten enumerated GET routes receive context;
new routes and all non-GET requests do not inherit that authority.

The context uses real CLOCK_REALTIME and CLOCK_BOOTTIME per request, fixed
/run/catplay, UID 0, and the existing bounded, typed private snapshot
readers. No arbitrary path, inline payload, live UDC source, phone
identifier enablement, action controller or platform radio assertion.
Existing active-source checks enforce same-boot and freshness; the older
Wi-Fi/firmware metadata paths retain their existing timestamp+mtime checks.
Absent/invalid/stale data stays 503; health reports only observed boot
clock. The pre-existing status route has its own independent contract.

Host regression exercises real TCP to an ephemeral loopback port with
SO_BINDTODEVICE=lo, the actual production client handler/parser/router/
writer and a temporary private fixture (not /run/catplay). It verifies
default disabled mode, 200 valid PCM and health, 503 missing/invalid/stale/
wrong UID or mode/symlink, 403 hostile Host/Origin and a different real
peer, POST rejection, no CORS, no-store, and identifier/action/admin
inaccessibility. The real AP subnet policy and nonexistent-interface
failure are also tested. No target listener started; no hardware changed.

Remaining gates: independent security review, target ARM OE build/ABI,
kernel interface-bind support and capabilities, actual AP/routing/firewall
and namespace/producer ownership, Safari/HTTPS, and separately authorized
device validation. The test loopback configuration is private to Rust
unit tests and cannot be selected by the CLI.
