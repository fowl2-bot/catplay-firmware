# Coordinator checkpoint — 20 November 2026 ~00:27 AEDT

Source of truth: DawnHA `port/v851se-i2c` outbox. Coordinator read remote refs and worker-owned uncommitted USB analysis only; **did not contact laptop/device**, change stock USB or edit worker/staging branches.

## Latest observed branch heads

- Staging `963ee54` unchanged.
- Integration disposable `test/v851se-post-rootfs-stream-review-20261120@9580caf`; predecessor rootfs policy at `1175e13`.
- Stock USB `work/v851se-stock-usb-debug@bd9eaa6` with two untracked **worker-owned** static analysis notes not yet pushed.
- Boot `2920d00`; kernel `110fe8a`; wireless `866e9e4`; runtime firmware `d992183`, engine `490b7a9`.

## Material decisions and evidence

- **USB NO-GO under previously approved experiment:** exact stock ARM32 `adbd` static call flow proves attempts to write UDC name to `g1/UDC` during FFS initialization, which can race stock `sunxi` UDC ownership. Parent `adbd` shell script configfs mount guard erroneously skips g1 creation when configfs already mounted. Not a live proof of bind, but sufficient to invalidate risk assumption of strictly unbound Gate A and gate B same-daemon readiness. Need revised separate permission for daemon/restart behavior, independently robust local host rollback and explicit user decision, or stop USB experiment. Historical descriptor bytes preserved; functionality not tested.
- **Rootfs/boot:** integration uses V851SE-only `quiet` rootless bootargs instead of false `root=/dev/initrd` with initramfs-less FIT; 473/475 disposable host/fixture tests pass, 2 expected skips. Native Rust targeted 47 passing and engine 25 passing. **Not** a confirmed bootable rootfs. Cannot select external NAND MTD/UBI location absent verified hardware partition/geometry or choose bundled RAM root without proof of fit in 64MiB and production FIT. Full BitBake still unavailable.
- **Other streams:** boot SPI-NAND simulation/source remains hardware-unproven, kernel tighter gadget ABI and reserve dedupe fixtures, wireless 120/120 source-backed tests and AP regulatory-country check, runtime BlueZ/USB/HCI reliability fixes. Actual same-head Linux/USB/AIC module target build and production FIT remain unverified.

Safety: no staging promotion, NAND/OOB/FEL, flashing, persistent stock writes, release or opaque firmware sharing. Worker handoffs only via Git.
