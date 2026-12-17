# boot-params device-tree contract

Source-level description of `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_params.rs`
as of 4eb1649 (merge of PR #768, the `mmc-async-probe` diagnostic slice for #448),
plus the #448 follow-up adding `boot-delay` diagnostics and reference-board DT
precondition tests. It describes what the boot code reads, not what any shipped
DTB contains.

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
| `mmc-async-probe` | string, at most 128 bytes | MMC host module the Anyka platforms may probe asynchronously | `None`, with a diagnostic |

`mmc-async-probe` is trimmed, must be non-empty UTF-8, may end in at most one NUL,
and every byte must be ASCII alphanumeric, `_` or `-`. Embedded NULs, string lists,
non-UTF-8 data, more than 128 bytes, or internal spaces and dots are rejected.
For example `ak3918-mmc`, `jz4740_mmc` and `sunxi-mmc` are accepted; `sunxi.mmc` is not.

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

Nothing is logged for a property that was read successfully.

## Reference-board DT preconditions

`boot_params::reference_board_dt_precondition_tests` reads the in-tree board
DTS sources (skipping cleanly when they are not packaged) and checks, after
comment stripping and against the exact `boot-params` node:

- `compatible` is exactly `"catplay,boot-params"`.
- Every declared property is one in this contract, so a typo or a property
  with no reader fails the test instead of silently doing nothing.
- `mfi-addr` is one cell in `1..=0x7f`, `mfi-bus` one cell fitting a byte, and
  `boot-delay` one u32 cell.
- String properties are non-empty, at most 128 bytes, and `mmc-async-probe`
  uses only the accepted characters.
- `v553-aic8800d80.dts` and `v851s3-aic8800d80.dts` keep `boot-delay = <4>`.
- `v851se-yunlian.dts` declares no USB/MFi endpoint property, keeping boot
  fail-closed for unverified Yunlian wiring.

`CATPLAY_REPO_ROOT` overrides repository-root discovery for a packaged tree.

## What this node does not control

USB/MFi endpoint names, buses and addresses are hardcoded per platform in
`boot_platform.rs`; they are not read from this node. Yunlian clears the inherited
endpoints and stays fail-closed. At 4eb1649 `mmc_async_probe` has no production
consumer: MMC modules are modprobed per platform in `boot_ultra.rs`, and the property
is only reported through the diagnostic above.

## In-tree users

`v553-aic8800d80.dts` and `v851s3-aic8800d80.dts` set `compatible` and `boot-delay = <4>`
only. No in-tree DTS sets `mmc-async-probe`.
