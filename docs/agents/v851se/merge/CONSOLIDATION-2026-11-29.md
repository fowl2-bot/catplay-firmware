# V851SE firmware source convergence (Orch #393)

## Scope and authority

This is an offline source consolidation candidate, NOT a qualified firmware release.
Orch v3 is authoritative. Older coordination records, inboxes and executable helper
instructions retained here are historical evidence, not current authorization.
No branch or archived worktree has been deleted; no build, flash, RF or device
operation is authorized by this document.

- Primary integration baseline: `f086de0147a7a3bf574f3e0ee758117446f65744` (reviewed integration).
- Registered default: `8fba7eb15b30262cbf8978c99f8d35b5d2ddcb9e` (legacy port).
- Kernel evidence tip: `005bf391898fcb3918eef6c39ded62c6b333bfb1` (#369).
- Runtime pin: `dd09da9c9d62a86a7de8578ae0cb061682827ffa` (#372/#377/#381).
- The two convergence merges preserve both histories. The current reviewed
  integration rootfs/FIT/UBI policy and ARMv7 runtime selection are retained.
  The kernel compiler expressions, native toolchain bootstrap, quoted Kconfig
  localversion, export checks and reviewed radio source remain available.
  Old port-only changes are coordination documentation/helpers; the conflicting
  outbox is preserved as a separate legacy-port snapshot.
- No production activation; BlueZ remains default.

## Branch inventory

Comparison against exact source convergence tip `2993fc60597a2e0c2a826922238a983d2a456a76` before this
inventory-only commit. Counts are unique reachable commits in the available
shallow Git history, not sums of independent patches. All 13 listed contained
refs are ancestors; the duplicate closed `orch/ws-50-nhkaqj` is also contained.
The seven recent research refs, FEL reader and five diagnostics/NAND/laptop refs
are intentionally not indiscriminately merged into the production source line.
Their commits and any archived checkouts remain available for issue-specific work.
Preserve their original history even if a particular tool is later cherry-picked.
This is not a declaration that every file of an ancestor is unchanged at the
candidate tip; later reviewed changes and the explicit conflict resolutions apply.

| Branch | Audited tip | Behind | Unique ahead | Disposition |
| --- | --- | ---: | ---: | --- |
| `port/v851se-i2c` | `8fba7eb15b30` | 465 | 0 | Contained; retain as historical reference |
| `research/aa-projection-prior-art-expanded` | `c2c9b5d3baf7` | 465 | 2 | Independent research/recovery; retain |
| `research/aa-proxy-rs-prior-art` | `4fc4cf1d0eab` | 465 | 1 | Independent research/recovery; retain |
| `research/carplay-generic-proxy-prior-art` | `c821ed3ba8b0` | 465 | 5 | Independent research/recovery; retain |
| `research/carplay-prior-art` | `b4b9b1ef0669` | 465 | 18 | Independent research/recovery; retain |
| `research/pi5-aa-encoder-tls-deep-dive` | `952672b6edeb` | 465 | 4 | Independent research/recovery; retain |
| `research/pi5-ax1800-aa-phone-source` | `06bd825d6cf0` | 465 | 3 | Independent research/recovery; retain |
| `research/v851se-dual-wifi` | `9a4d51849bf3` | 465 | 1 | Independent research/recovery; retain |
| `research/v851se-fel-v2` | `104b12e750c2` | 348 | 2 | Independent research/recovery; retain |
| `staging/v851se-cycle-20261119` | `963ee54a52d7` | 348 | 0 | Contained; retain as historical reference |
| `test/v851se-20261121-reviewed` | `f086de0147a7` | 77 | 0 | Contained; retain as historical reference |
| `test/v851se-head-1755-20261120` | `5afd5308d11a` | 271 | 0 | Contained; retain as historical reference |
| `test/v851se-head-review-20261120-0029` | `cc889ebffe19` | 305 | 0 | Contained; retain as historical reference |
| `test/v851se-integration-morning-20261120` | `1345a575d5c0` | 297 | 0 | Contained; retain as historical reference |
| `test/v851se-post-rootfs-stream-review-20261120` | `9580caf0b466` | 323 | 0 | Contained; retain as historical reference |
| `test/v851se-rootfs-exacthead-review-20261119` | `1175e1388694` | 339 | 0 | Contained; retain as historical reference |
| `work/laptop-mcp-troubleshooting` | `b6a21f0f50ea` | 480 | 29 | Independent diagnostics/NAND; retain for scoped review |
| `work/nand-package-closure` | `eac14f5503e3` | 400 | 75 | Independent diagnostics/NAND; retain for scoped review |
| `work/nand-pairing-review` | `fbaeadc12261` | 400 | 75 | Independent diagnostics/NAND; retain for scoped review |
| `work/nand-recovery-review` | `882323c5d6c0` | 400 | 77 | Independent diagnostics/NAND; retain for scoped review |
| `work/v851se-boot` | `6143dea87dfb` | 468 | 0 | Contained; retain as historical reference |
| `work/v851se-integration` | `dc29b07a8bd5` | 482 | 0 | Contained; retain as historical reference |
| `work/v851se-kernel` | `005bf391898f` | 422 | 0 | Contained; retain as historical reference |
| `work/v851se-runtime` | `5592da62d79d` | 476 | 0 | Contained; retain as historical reference |
| `work/v851se-stock-usb-debug` | `68ef3b6a5bc0` | 400 | 75 | Independent diagnostics/NAND; retain for scoped review |
| `work/v851se-wireless` | `1c264fffe8e2` | 460 | 0 | Contained; retain as historical reference |

## Verification

- Supervised operation `op-50-ts8p07`: initial host regression, 1 baseline
  source-invariant failure (double typed JSON parse in status projection),
  missing host CPP for DTB fixtures. All other suites passed with documented skips.
- `op-52-hkr0hv`: pinned public kernel headers verified; real local CPP/DTC
  compile fixtures 8/8 pass; full integration Python suite 150 methods,
  143 pass / 7 skip after fixing baseline double parse.
- `op-54-4skv3g`: native OTA status Rust tests 7/7 pass, including new
  projection regression. No target execution.
- Boot 81 methods (75 pass/6 skip); wireless 156 (145 pass/11 skip);
  runtime source bundles 2; kernel artifact/config/gadget/internal/export/staging
  fixture suites and cache tests pass. Across the Python suites rerun as needed:
  513 methods, 489 pass, 24 expected skips.
- Static V851SE configuration check passes, explicitly build-only/not flash-safe.
- Exact runtime bundle staging succeeds, 971 runtime and 38 gadget blobs
  verified. Gadget payload unchanged; dashboard pin unchanged.
- Source-level correction of a baseline test failure is separately committed.
  Real target package and rootfs/FIT/64 MiB proof remain #5; physical SSH/boot
  recovery and CarPlay handoff remain #332/#333.
- The shallow hub, existing target artifacts, historic build reports and
  passing component tests are not substitutes for an exact combined image build.
  No heavy build was run. Disk free was below 35 GiB; preserve shared build
  artifacts and avoid a new heavyweight build until headroom is restored.

Original test logs remain under
`/data/workspace/v851se-consolidation-test.s0TtZm` and the Orch operation logs.
