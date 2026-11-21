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

## 2026-11-22 10:04 AEDT — kernel owner ARM Image mapping fix accepted

Integration ordinary-merged kernel **`work/v851se-kernel@1f822f185d7d342b0a6cec0b764de152e57ba76a`**
into **only** the owned disposable review branch (merge commit
`33043202700d48fa0817ada23c33ec0d0b356554`). The peer fix
`f4a223a9e420feefbc0c3027200655d5949cf345` derives ARM kernel Image
base from `_text` in `.head.text` and permits `_stext` later in `.text`;
rejects missing `_text`, out-of-range `_stext`, and conflicting BSS aliases.
Its native link smoke was completed **by the kernel owner**, not repeated
as a new production target here. Inheritance also includes kernel owner's
read-only Ninja `-n` checkpoint: **885 LLVM22 native tasks pending**,
no target Clang Image, `.config`, `System.map`, modules or production FIT.

### New complete current-source host-only acceptance

After ordinary merge, all private pinned fixtures and toolpaths were
reused with `sh .ci/v851se-offline-acceptance.sh`, with **578 total methods:
577 PASS, 1 expected skip**. The only additional two methods are the
kernel owner's new ARM link-boundary regression methods: kernel artifacts
**53/53**, compared with prior integrated 51/51. All other suite counts
remain 59 integration (58/1 expected skip), 161 boot, 6 Kconfig, 8 real
compiled DTS, 23 gadget ABI fixtures, 141 AIC/BusyBox/ARM ELF fixtures,
1 runtime, and 126 offline stock USB. Current-source V851SE config checker
and private root-medium JSON PASS, explicitly **not bootable/not flashable**.

Because a previous overlapping Integration invocation committed while
another host suite was running, the acceptance script now rejects dirty
tracked inputs at start and verifies Git **HEAD, branch and tracked diff**
unchanged at completion; these checks are **not** an exclusive cross-session
lock, but prevent a silent passing report when a concurrent writer changes
the reviewed tree. Syntax check and dirty-source negative probe (exit 2)
PASS; successful current-source suite printed exact unchanged
`89c970aeea2e4cad253778107d922c95a281dcbc`. A local nonblocking
`flock` was used for merge; another writer must cooperate with it for
exclusive protection. This source-guard change was committed at `89c970a`;
the new report/checkpoint commit is an additional descendant.

**Issue state and restrictions unchanged:** Rhizome ISSUE-4 DONE as source
no-go, ISSUE-5 BLOCKED/no lease. Hardware enclosure stays closed, no
internal UART/pads; no real USB recovery entry, NAND root location or
production memory/CMA range proof. USB owner `e2f665d` remained unchanged
at review; coordinator-only staging `963ee54` unchanged. No target LLVM
build, device operation, new schedule/automation, peer branch mutation,
firmware release or staging promotion. Next required producer evidence is
real exact-source ARM `.config`, Image/System.map/Module.symvers, gadget/
wireless packages, production FIT/DTB and a separate externally verified
safe root/recovery mechanism. Rerun production contracts only after those
artifacts materialise and ISSUE-5 becomes eligible.
