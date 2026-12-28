# v851se-diag-probe

Deliberate host-side trigger for the V851SE Yunlian boot diagnostic window.

Run this on the computer connected to the dongle before/while the dongle
boots. It waits for the recovery NCM interface (host-side MAC
`02:00:00:00:00:01`), then repeats the exact UDP magic datagram
`CARLINKIT-DIAG-PROBE-V1\n` to the device IPv6 link-local address `fe80::2`
on UDP port `19997`. No DHCP lease is needed; the host needs an IPv6
link-local address on the NCM interface (normal OS autoconfiguration).

```sh
cargo run --release --offline --manifest-path tools/v851se-diag-probe/Cargo.toml -- \
  [--iface NAME] [--target fe80::2] [--port 19997] \
  [--timeout-ms 15000] [--interval-ms 100]
```

Only this deliberate magic payload keeps the dongle in diagnostics. Automatic
DHCP, IPv6 router/neighbor discovery, ARP, or USB enumeration alone does not
count and CarPlay starts normally after the window.
