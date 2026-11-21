# V851SE complete private host-only acceptance, 2026-11-22 09:45 AEDT

**Integration logical owner** `carplay.v851se.integration`; **own branch**
`test/v851se-20261121-reviewed`, source parent
`52b20cd3fe9bc2d863121173d22abd270294b9b8`. This is a fresh offline
acceptance on already reviewed code, **not** a new Rhizome ISSUE-4 claim or
permission to start blocked ISSUE-5. Invocation was `manual/direct-user-message`
(self-reported to Rhizome invocations ledger). The exact new Git HEAD is the
commit including this report; use `git rev-parse HEAD`.

## Full matrix — reproducible host execution, no actual target build

New `.ci/v851se-offline-acceptance.sh` runs all retained specialist source,
fixture and compiled-board regressions **without BitBake, USB, device access,
network fetching, flashing, staging or heavy target compilation**. Requires
all optional fixture inputs explicitly: cached patched U-Boot tree with pinned
base `3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7`, pinned Radxa AIC
source `6e076049b719ac2ff7ce5c92786a680407b11cdb`, BusyBox source,
private native host/GNU ARM binutils, offline CPP/DTC and SHA-pinned Linux
header cache, current GNU ARM U-Boot/SPL synthetic FIT/DTB fixtures and
libfdt. Missing paths/unknown source base **fail before tests**, not silently
skip. Native SPI-NAND C harness runs against a fake controller with
ASan/UBSan enabled. Fixtures stay local, not published.

| Test suite | Methods | Passed | Expected skipped |
|---|---:|---:|---:|
| Integration preflights and root-medium source guard | 59 | 58 | 1 |
| Boot/U-Boot/FIT, actual native SPI-NAND C harness, synthetic open FIT | 161 | 161 | 0 |
| Kernel linked-artifact validator *negative fixtures* | 51 | 51 | 0 |
| Kernel machine config | 6 | 6 | 0 |
| Actual native CPP/DTC compiled-board and negative fixtures | 8 | 8 | 0 |
| Five gadget module ABI synthetic fixtures | 23 | 23 | 0 |
| Wireless pinned AIC/BusyBox and small true ARM ELF fixtures | 141 | 141 | 0 |
| Runtime source-bundle | 1 | 1 | 0 |
| Stock USB **offline-only** diagnostic suite | 126 | 126 | 0 |
| **Total** | **576** | **575** | **1** |

One expected skip: pinned OE-Core's internal Rust target code is not populated
*inside this Git worktree*, even though previously used **private exact pinned
Yocto submodule sources** are available. Existing private pinned `bitbake -p`
and six expanded `bitbake -e` confirmations are **historical**, not rerun here;
the helper explicitly does **not** rerun them or invoke owner-locked LLVM.

Additional source-config checker and new root-medium JSON proof **PASS**,
with `rootfs_bootability_verified=false`, `flashable=false`, and
`production_fit_placements_verified=false`. Preflight wrapper `sh -n` PASS;
missing `V851SE_CPP` negative probe exits code 2 before any test. Earlier
attempts initially failed for ordinary absent `cpp`, `libisl`, `libyaml` and
assembler PATH/libraries on this minimal host; the final matrix was rerun
successfully with existing **private** tool binaries/libraries only. No
system packages installed or kernel worker cache changed. Reproduction:
export required `V851SE_*` tool/fixture paths, `ARM_GNU_TOOLCHAIN_BIN`,
`AIC8800_SOURCE`, `BUSYBOX_SOURCE`; invoke
`sh .ci/v851se-offline-acceptance.sh`. The shell preflight names missing
variables explicitly. Private fixture paths and exact flags are in the
Integration worker's appended `STATUS.md` and inherited host private caches.

## Independent new USB/recovery facts (documentation read only)

USB owner `work/v851se-stock-usb-debug@e2f665da3d92aabf7659a9944723ff490aaa6844`
identified the enclosure model from previously supplied project photos as
**Mini SE, non-SD** for the V851SE target; the separate SD dongle is AX1800.
The user explicitly declined enclosure opening: **no UART pad access,
internal button hunting or shorts**. Existing USB Windows history lacks a
confirmed 1f3a:efe8 FEL device entry, which does **not** prove FEL is impossible.
Stock recovery evidence also has an unresolved saved command `extend` versus
CRC-valid `recovery` volume, and saved 0x44800000 boot staging address beyond
Linux's described 64 MiB DDR range. Neither board-safe FEL entry, independent
external USB RAM recovery, stock verification policy nor bootloader runtime
memory is established. Only the original USB worker may perform physical
operations; no integration hardware work took place.

## Unchanged actual production gates

- Kernel owner `work/v851se-kernel@a935126960ad5fc2ba54c2be1202eb5eb1001e12`
  has not supplied linked current Clang/full-LTO ARM Image, `.config`,
  `System.map`, `Module.symvers`, five gadget and three AIC `.ko` target artifacts.
- No current-source production FIT or real EROFS/UBI image/rootfs manifest
  exists here; source metadata remains separate external EROFS and UBI
  `persist`, ramdisk-free FIT with rootless `quiet`. External NAND partition,
  MTD/ubiblock root mapping, ECC/OOB/bad blocks and verified kernel mount
  remain unproven.
- DRAM `0x40000000..0x44000000` (64 MiB); 16 MiB CMA requested but real
  placement unknown; FDT load *candidate* `0x43000000`. No production
  kernel/decompress/SPL overlap proof. No approved recovery or firmware release.
- At start, `/proc` showed no active kernel LLVM/BitBake/Ninja process;
  host free swap ~1.7 GiB, free data disk ~108 GiB, neither overrides the
  kernel owner's exclusive guarded build and 1 GiB swap-floor.
- Rhizome **ISSUE-4 done** as an explicit root-medium NO-GO, no active lease;
  **ISSUE-5 blocked** pending above real artifacts. Staging
  `staging/v851se-cycle-20261119@963ee54a52d7f6636fabac5ed1531c575ad20d7c`
  unchanged. No peer branch, firmware or automation mutation.

**Next:** Ask the coordinator to treat the full private host matrix as tested
source evidence only. When the kernel owner produces source-matched ARM linked
artifacts and the USB owner separately establishes non-invasive external
recovery/mapping evidence, atomically claim only eligible ISSUE-5 and execute
production ABI/FIT/64 MiB/root acceptance. Until then all physical/boot/release
gates stay closed.
