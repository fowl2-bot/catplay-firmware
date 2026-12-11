# jLap USB recovery

Host-side Dell embedded-controller research has moved to the dedicated
Orch repository **dell-ec-research**, branch **main**, initial import
`a9732a18faef6873070381ff301e04d0dea2f9bf`, ongoing issue **#977**.
The full research notes, evidence manifest and offline analysis tools
are retained there. Previous CatPlay issues #905, #945 and #976 and
PR #595 preserve the original history.

## CatPlay recovery baseline

- The V851SE dongle on jLap has a verified native RTC S3 recovery
  observation (Orch #835): uptime decreased from 29106.32 s to 30.83 s,
  while the host boot ID remained unchanged.
- Root-port disable and controller D3hot re-enumerated the device without
  rebooting it. Re-enumeration is not proof of VBUS removal.
- Native RTC S3 remains the fallback, subject to the existing host
  coordination, device leases, storage preparation and approval
  requirements. Do not change the headless systemd sleep policy.
- Independent USB VBUS switching while the host remains in S0 is not
  established. A verified externally switched supply or manual
  disconnect remains a possible alternative.
- Dell EC investigation is independent of CatPlay firmware and encoder
  development. Do not block them on issue #977.

For general recovery constraints, see
[USB recovery options](agents/v851se/stock-usb/USB-RECOVERY-POWER-OPTIONS.md).
