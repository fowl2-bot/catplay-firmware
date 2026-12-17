# boot-params device-tree contract

Source-level description of `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_params.rs`
as of 4eb1649 (merge of PR #768, the `mmc-async-probe` diagnostic slice for #448).
It describes what the boot code reads, not what any shipped DTB contains.

## Node

- Path: `/boot-params` under `/proc/device-tree`, falling back to
  `/sys/firmware/devicetree/base`.
- `compatible = "catplay,boot-params"` is required. A node without it is ignored and
  the built-in defaults are used.

## Properties

| Property | Type | Meaning | Missing or malformed |
|---|---|---|---|
| `boot-delay` | u32, big-endian, seconds | Extra delay before `g_iphone` load and CatPlay start | `0`, silently |
| `fel-reboot-via-softbrick` | presence only | Softbrick boot0 before a reboot to enter USB BootROM | `false` |
| `mmc-async-probe` | string, at most 128 bytes | MMC host module the Anyka platforms may probe asynchronously | `None`, with a diagnostic |

`mmc-async-probe` is trimmed, must be non-empty UTF-8, may end in at most one NUL,
and every byte must be ASCII alphanumeric, `_` or `-`. Embedded NULs, string lists,
non-UTF-8 data, more than 128 bytes, or internal spaces and dots are rejected.
For example `ak3918-mmc`, `jz4740_mmc` and `sunxi-mmc` are accepted; `sunxi.mmc` is not.

## Diagnostics

`BootUltra::boot_early` logs `[boot] DT boot-params/mmc-async-probe: <issue>`:

| Issue | Meaning |
|---|---|
| `missing DT boot-params node` | No compatible node was found; defaults are in use |
| `missing DT boot-params/mmc-async-probe` | Node present, property absent |
| `invalid DT boot-params/mmc-async-probe` | Property present but unusable |

Nothing is logged when the property is read successfully.

## What this node does not control

USB/MFi endpoint names, buses and addresses are hardcoded per platform in
`boot_platform.rs`; they are not read from this node. Yunlian clears the inherited
endpoints and stays fail-closed. At 4eb1649 `mmc_async_probe` has no production
consumer: MMC modules are modprobed per platform in `boot_ultra.rs`, and the property
is only reported through the diagnostic above.

## In-tree users

`v553-aic8800d80.dts` and `v851s3-aic8800d80.dts` set `compatible` and `boot-delay = <4>`
only. No in-tree DTS sets `mmc-async-probe`.
