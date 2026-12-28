# V851SE RAM-only USB admission test harness (#991)

This crate carries the V851SE Yunlian Stage-N1 USB admission harness used on
the real dongle. It is offline-buildable and deliberately never runs against
NAND, `/mnt/*`, `/dev/mtd*`, or `/usr/bin/catplay_c2a` (RAM-only diagnostic
paths only).

## Host CLI

`v851se-usb-ram-test` talks to Stage-N1's CDC-ACM diagnostic serial console
(`/dev/ttyACM0`) using the `PING`/`STATUS`/`SH` protocol validated in
`src/lib.rs`:

```sh
cargo test --offline
cargo clippy --offline --all-targets -- -D warnings
cargo run --offline --bin v851se-usb-ram-test -- probe /dev/ttyACM0
```

The serial CLI still uses the target's existing Stage-N1 `SH` command for
one-off read-only probing. It does not upload or add shell scripts.

## Device-side Rust binaries

The original `device-scripts/` shell scripts and C `insmod_params` helper were
ported to compile-time-checked Rust in this crate:

- `insmod_params` replaces `device-scripts/insmod_params.c`; it invokes
  `init_module(2)` directly with module parameters because Stage-N1's BusyBox
  `insmod` ignores parameters.
- `test-recovery-gadget` replaces `device-scripts/test-recovery-gadget.sh`
  (b1 recovery NCM path, Rust `TcpListener` greeting on `:19999`, logs
  `/tmp/test_b1.log`).
- `test-g-iphone` replaces `device-scripts/test-g-iphone.sh` (a `g_iphone.ko`
  admission plus b2 recovery NCM path, Rust `TcpListener` greeting on `:19998`,
  logs `/tmp/test_a.log`).

Build the ARMv7 static device binaries for upload to Stage-N1 (`/tmp/mods`):

```sh
cargo build --release --offline --target armv7-unknown-linux-musleabihf \
  --bin insmod_params --bin test-recovery-gadget --bin test-g-iphone
```

This requires the `armv7-unknown-linux-musleabihf` Rust std target and a
static ARM musl linker. When using a `zig cc` linker wrapper, pass
`-C link-self-contained=no` in `RUSTFLAGS` to avoid duplicate CRT objects.

Do not commit built binaries, module `.ko` files, keys, or private firmware.
