# Phase 2 runners: 2B WDT-in-FEL proof and 2C Stage-N1 RAM-preview boot

Self-contained host (Windows/jLap) and WSL runners for the CatPlay V851SE
NAND bring-up. Both runners are **offline-testable**: nothing here talks to
hardware until the operator runs a `.ps1` on jLap.

| File | Role |
| --- | --- |
| `phase2b-wdt-fel.ps1` | 2B host orchestrator: COM4 pre-check, `REBOOT_FEL`, FEL poll, usbipd attach, fowlt interactive task |
| `phase2b-wsl.sh` | 2B WSL proof: read-only SPI-NAND identity probe, WDT probes, GP3 retention, FEL disarm hold |
| `phase2c-ram-preview.ps1` | 2C host orchestrator: FEL entry, usbipd attach, RAM boot dispatch, gadget/COM4/TCP verification |
| `phase2c-wsl.sh` | 2C WSL dispatch: hash-verified helper SPL + U-Boot proper + Stage-N1 FIT, zero NAND touches |
| `parse_phase2_results.py` | Turns the evidence-tag transcripts into `phase2b/2c-verdict.json` |
| `test_phase2_runners.py` | Offline verification: syntax, safety invariants, pinned hashes, mocked verdicts |

## Staging on jLap

Copy this directory anywhere readable by the console user, then stage under
`C:\ProgramData\CatPlay\phase2-ro` (the `.ps1` preflight stages what it can
from its own folder and hash-asserts everything):

```
C:\ProgramData\CatPlay\phase2-ro\
  phase2b-wsl.sh  phase2c-wsl.sh  parse_phase2_results.py
  pinned\sunxi-spl.bin                7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d
  pinned\u-boot.bin                   c96ff38f2542a35c3a9a16244ddd79abd25c19501e7c841f5005bdce8e4907ec
  pinned\stage-n1-ram-preview.fit     4fa237fc82250c793231d8adadb0880e2e861f351f7fd03eb9d41669e6cff197
  spl-fel-window\{probe-brom-and-wdt.sh, fel-catch-disarm.sh, out\SHA256SUMS,
      out\sunxi-spl-wdt-fel-probe.bin, out\sunxi-spl-wdt-fel-probe-entry-0x20.bin}
  spinand-reader\{fel_spinand_probe_xfel.py, out\fel_spinand_probe_sram.bin}
```

The `pinned\` files come from the proven `l3b-boot.sh` RAM boot pair plus
`nand-image/out/stage-n1-ram-preview.fit`; load addresses (`0x28000`,
`0x41000000`, `0x42000000`) are exactly those of `l3b-boot.sh`.

## Running

From an **elevated** PowerShell on jLap (any context; the console user must
be `JLAP\fowlt`):

```powershell
.\phase2b-wdt-fel.ps1     # then, with the board left in FEL:
.\phase2c-ram-preview.ps1
```

Each outer run registers/starts (or re-attaches to) its interactive
scheduled task, polls it, and prints `TASK_RESULT`, `RUNNER_RC`, log tails
and the verdict JSON. If the task is still running when the poll budget is
exhausted it stays registered; re-run the same script to resume waiting.

Outputs under `C:\ProgramData\CatPlay\phase2-ro`:
`phase2b-task.log`, `phase2b-wsl.log`, `phase2b-verdict.json`,
`phase2b-probe-*.detail.log`, `phase2b-disarm.detail.log`, and the
`phase2c-*` equivalents. Phase 2B skips the independent BootROM dump because a failed bulk read can
stall FEL. The standalone probe helper retains its private WSL dump mode.

## Verdicts

`phase2b-verdict.json` (written by the parser from the tag transcript):

- `wdt_in_fel_proven` - both WDT probes armed the six-second watchdog, the
  USB identity dropped and returned within the observation window near the
  expiry time, the freshly cleared-then-rewritten GP3 marker
  (`0x0709010c = 0x43504635`) survived the warm reset, and FEL answered
  afterwards.
- `gp3_retained` - the marker survived the reset on both variants.
- `fel_disarm_proven` - the MODE stop word (`0x020500b8 = 0x16aa0000`)
  landed through FEL after dispatch, FEL held past the maximum window on
  the same USB address, and the ROM version still answered.
- `recommended_spl` - `5sfel` when everything above holds, otherwise the
  explicit GP2-handler fallback `gp2only`; `null` plus `conclusive: false`
  when the run aborted early (see `missing_tags` / `abort_reason`).

`phase2c-verdict.json`:

- `ram_preview_boot_proven` - pinned artifacts hash-verified, helper SPL
  returned to FEL with the CPRAMv01 handoff record intact, the
  `stage-n1-ram-preview.fit` boot dispatched, the `1d6b:0104` NCM gadget
  enumerated with `10.42.0.1/24` local, COM4 answered `PING`
  (`ncm=1`), `STATUS` (`zero_nand=1 ncm=1`), `WDT`, `MEM`, and
  `SH ls /dev/mtd*` reported no device nodes, and
  `10.42.0.1 -> 10.42.0.2:9001` was TCP-reachable.
- `conclusive: false` marks an aborted procedure, independent of a negative
  proof result.

## Safety rules baked in

1. WSL `xfel` only runs inside the proven `JLAP\fowlt` interactive
   scheduled task; the SSH orchestration context never touches WSL.
2. No file is ever named `com1..com9` (Windows resolves those as DOS
   devices); `COM4` appears only as the serial port name.
3. `.NET` sockets bind explicitly to `10.42.0.1` (the NCM adapter has
   `-SkipAsSource`), call `GetStream()` before closing, and omit
   `Shutdown` on the receive-only reachability probe.
4. COM4 readers ignore the async `HEARTBEAT` / `CATPLAY_L3B_DIAG` lines and
   read `SH` replies until `SH_END rc=`.
5. The `C:\ProgramData\CatPlay\phase2-ro` staging root and the
   line-based COM4 exchange stay compatible with the established
   `serial_helper.ps1` pattern.
6. No direct `xfel` NAND-flash subcommand and no raw reset/write-enable
   SPI opcodes are issued anywhere; FEL-mode SPI-NAND checks use only the
   bundled read-only `fel_spinand_probe_xfel.py` payload.
7. `brom.bin` is kept only in a mode-0700 directory under the WSL home,
   never in Git and never on a Windows mount.

## Offline tests

```sh
bash -n phase2b-wsl.sh phase2c-wsl.sh
python3 -m unittest discover -s /data/workspace/catplay-nand-bringup/phase2-runners -v
```

The suite validates shell syntax, PowerShell brace balance, the staging
layout invariants above, the pinned SHA-256 assertions against the real
artifacts in `../spl-fel-window/out/`, `../spinand-reader/out/` and
`../nand-image/out/`, and the verdict parser against mocked transcripts.
