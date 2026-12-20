# boot-params device-tree contract

Source-level description of `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_params.rs`
after the Stage 6B DT-driven USB/MFi/MMC wiring change (#435), rebased on
the `boot-delay` diagnostics and reference-board DT precondition tests from
#448. It describes what the boot code reads and what shipped board DTs declare,
not what any built DTB contains.

## Node

- Path: `/boot-params` under `/proc/device-tree`, falling back to
  `/sys/firmware/devicetree/base`.
- `compatible = "catplay,boot-params"` is required. A node without it is ignored and
  the built-in defaults are used.

## Properties

| Property | Type | Meaning | Missing or malformed |
|---|---|---|---|
| `boot-delay` | u32, big-endian, seconds | Extra delay before `g_iphone` load and CatPlay start | `0`, with a diagnostic |
| `fel-reboot-via-softbrick` | presence only | Softbrick boot0 before a reboot to enter USB BootROM | `false` |
| `mmc-async-probe` | string, at most 128 bytes | MMC host module to probe asynchronously on every platform | `None`, with a diagnostic; async MMC probe is skipped |
| `main-udc` | required string, at most 128 bytes | Device-mode UDC for CatPlay/g_iphone and recovery | Required USB/MFi wiring fails closed |
| `main-role-switch` | required string, at most 128 bytes | Main role-switch controller written to `device` | Required USB/MFi wiring fails closed |
| `main-rs-name` | optional string, at most 128 bytes | `g_iphone` `rs_name` override | Absent omits `rs_name`; present-but-invalid fails USB/MFi wiring closed |
| `extra-udc` | optional string, at most 128 bytes | Extra UDC (i.MX USB-A port) | Absent omits `udc_extra`; present-but-invalid fails USB/MFi wiring closed |
| `extra-role-switch` | optional string, at most 128 bytes | Extra role-switch controller written to `host` by `ImxBootUtil::setup_usb` | Absent skips the extra role write; present-but-invalid fails USB/MFi wiring closed |
| `mfi-bus` | required u32 cell, `0..=0xff` | MFi signer I2C bus offset | Missing, malformed, truncated/extra cells or `> 0xff` fail USB/MFi wiring closed |
| `mfi-addr` | required u32 cell, `1..=0x7f` | MFi signer 7-bit I2C address | Missing, malformed, truncated/extra cells, `0` (general call) or `> 0x7f` fail USB/MFi wiring closed |

`mmc-async-probe` is trimmed, must be non-empty UTF-8, may end in at most one NUL,
and every byte must be ASCII alphanumeric, `_` or `-`. Embedded NULs, string lists,
non-UTF-8 data, more than 128 bytes, or internal spaces and dots are rejected.
For example `ak3918-mmc`, `jz4740_mmc` and `sunxi-mmc` are accepted; `sunxi.mmc` is not.

The USB/MFi string properties use the same bounded-read rules but also allow `.`
because controller/UDC names contain dots (for example `13500000.usb` and
`musb-hdrc.2.auto`). They are trimmed, non-empty UTF-8, at most one trailing NUL,
at most 128 bytes, and every byte must be ASCII alphanumeric, `.`, `_` or `-`.
Embedded NULs, string lists, non-UTF-8 data, internal spaces and oversized values
are rejected.

## USB/MFi hardware contract

USB/MFi wiring is read exclusively from this node. `main-udc`,
`main-role-switch`, `mfi-bus` and `mfi-addr` are all-or-nothing: if any required
property is missing or malformed, or any optional property is present but
malformed, `BootParams::hardware()` fails closed and the profile exposes no
`main_udc`, `main_role_switch`, `mfi_bus` or `mfi_dev_addr`. Consumers then
derive `carplay_io()`/`recovery_io()` as `None`, so CatPlay/g_iphone receiver
startup, recovery-gadget binding and disruptive WebUI preconditions are disabled
rather than falling back to a hard-coded reference-board tuple.

`BootPlatform::V851SeYunlian` stays fail-closed on USB/MFi regardless of any
values supplied by its DT: its profile clears every USB/MFi endpoint and keeps
the local signing endpoint. Yunlian declares only `mmc-async-probe` here.

## MMC contract

`mmc-async-probe` is read once by `BootUltra::boot_early` and drives the single
shared asynchronous modprobe path for every platform. A missing or invalid
property logs its diagnostic and skips probing instead of using a per-platform
fallback module. The per-platform `jz4740_mmc`/`sunxi-mmc` branches were removed.

## Diagnostics

`BootUltra::boot_early` logs `[boot] DT boot-params/<property>: <issue>` for
`boot-delay` and `mmc-async-probe`:

| Issue | Meaning |
|---|---|
| `missing DT boot-params node` | No compatible node was found; defaults are in use |
| `missing DT boot-params/boot-delay` | Node present, `boot-delay` absent |
| `invalid DT boot-params/boot-delay` | `boot-delay` present but not exactly one big-endian u32 cell |
| `missing DT boot-params/mmc-async-probe` | Node present, `mmc-async-probe` absent |
| `invalid DT boot-params/mmc-async-probe` | `mmc-async-probe` present but unusable |
| `missing or invalid DT boot-params/main-udc` | Required USB/MFi property unavailable |
| `missing or invalid DT boot-params/main-role-switch` | Required USB/MFi property unavailable |
| `missing or invalid DT boot-params/mfi-bus` | Missing, malformed or `> 0xff` bus cell |
| `missing or invalid DT boot-params/mfi-addr` | Missing, malformed, `0` or `> 0x7f` address cell |
| `invalid DT boot-params/<optional>` | Present-but-invalid `main-rs-name`, `extra-udc` or `extra-role-switch` |

Nothing is logged for a property that was read successfully. `BootParams`
retains the deterministic issue strings (`boot_delay_issue()`, `mmc_issue()`,
`hardware_issue()`), with defaults reporting `missing DT boot-params node`.
`BootUltra::boot_early` additionally logs
`[boot] DT USB/MFi wiring unavailable: <issue>` when `hardware()` fails closed.

## Reference-board DT preconditions

`boot_params::reference_board_dt_precondition_tests` reads the in-tree board
DTS sources (skipping cleanly when they are not packaged) and checks, after
comment stripping and against the exact `boot-params` node:

- `compatible` is exactly `"catplay,boot-params"`.
- Every board source listed by the test declares a `boot-params` node, so a
  board cannot silently lose its wiring.
- Every non-Yunlian board declares the full all-or-nothing USB/MFi tuple
  (`main-udc`, `main-role-switch`, `mfi-bus`, `mfi-addr`), because the parser
  admits no USB/MFi consumer without it.
- `mmc-async-probe` is declared exactly where a host module was previously
  probed per platform (`jz4740_mmc` for the Ingenic mini, `sunxi-mmc` for the
  Sunxi V821/V851 boards and Yunlian) and absent for i.MX.
- Every declared property is one in this contract, so a typo or a property
  with no reader fails the test instead of silently doing nothing.
- `mfi-addr` is one cell in `1..=0x7f`, `mfi-bus` one cell fitting a byte, and
  `boot-delay` one u32 cell.
- String properties are non-empty, at most 128 bytes, and use the accepted
  characters (`mmc-async-probe` without dots; USB/MFi strings with dots).
- `v553-aic8800d80.dts` and `v851s3-aic8800d80.dts` keep `boot-delay = <4>`.
- `v851se-yunlian.dts` declares no USB/MFi endpoint property, keeping boot
  fail-closed for unverified Yunlian wiring.

`CATPLAY_REPO_ROOT` overrides repository-root discovery for a packaged tree.

## Shipped board declarations

| Board DTS | main-udc | main-role-switch | main-rs-name | extra-udc | extra-role-switch | mfi-bus | mfi-addr | mmc-async-probe |
|---|---|---|---|---|---|---|---|---|
| `imx6ul-c2a.dtsi` | `ci_hdrc.1` | `ci_hdrc.1` | - | `ci_hdrc.0` | `ci_hdrc.0` | `<1>` | `<0x11>` | - |
| `carlinkit-mini-ultra-nor.dts` | `13500000.usb` | `13500000.usb` | - | - | - | `<0>` | `<0x10>` | `jz4740_mmc` |
| `woo.dts` | `musb-hdrc.1.auto` | `44100000.usb` | - | - | - | `<1>` | `<0x11>` | `sunxi-mmc` |
| `v553-aic8800d80.dts` | `musb-hdrc.2.auto` | `4100000.usb` | `4100000.usb` | - | - | `<3>` | `<0x10>` | `sunxi-mmc` |
| `v851s3-aic8800d80.dts` | `musb-hdrc.2.auto` | `4100000.usb` | `4100000.usb` | - | - | `<3>` | `<0x10>` | `sunxi-mmc` |
| `v851se-yunlian.dts` | - | - | - | - | - | - | - | `sunxi-mmc` |

## Intended DT/boot semantic differences

1. USB/MFi/UDC wiring is DT data, not platform constants. A board whose DT lacks
   `boot-params` (or has an invalid one) fails closed: no CatPlay/g_iphone
   receiver binding and no recovery-gadget UDC/role-switch binding. All shipped
   board DTs declare the values, so behavior with a valid DT is unchanged.
2. MMC async probing moves from per-platform branches to `mmc-async-probe`.
   V851SE still probes `sunxi-mmc`, i.MX probes none, and a missing property now
   skips the probe instead of falling back to a platform default. A single
   shared path replaces the per-platform modprobe branches.
3. `main-rs-name` is new and optional; only V851S3/V553 declare it, preserving
   `g_iphone rs_name=4100000.usb`.
4. `mfi-bus`/`mfi-addr` are DT cells with fail-closed bounds (`mfi-bus <= 0xff`,
   `mfi-addr` in `1..=0x7f`). `CatplayConfig` renders `dev_addr` as `0x%02x`,
   byte-identical to the previous `0x10`/`0x11` strings.
5. i.MX role-switch paths come from `main-role-switch`/`extra-role-switch`; a
   missing hardware node skips the role writes instead of guessing controllers.
6. V851SE Yunlian keeps its fail-closed USB/MFi posture and declares only MMC.
   SPI0 NAND, SDIO1, TWI3, UART2, i2c-gpio and usb_otg peripheral mode are
   untouched; NAND/recovery production code is not modified.

## In-tree users

- `v553-aic8800d80.dts` and `v851s3-aic8800d80.dts` declare the V851S3 reference
  USB/MFi wiring, `mmc-async-probe = "sunxi-mmc"` and `boot-delay = <4>`.
- `v851se-yunlian.dts` declares `compatible` and
  `mmc-async-probe = "sunxi-mmc"` only.
- `imx6ul-c2a.dtsi`, `carlinkit-mini-ultra-nor.dts` and `woo.dts` declare their
  board USB/MFi wiring as listed above; `woo.dts` and the mini DTS also declare
  their MMC host module.
