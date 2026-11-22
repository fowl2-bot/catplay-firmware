# V851SE ISSUE-81: independent kernel build review (2026-11-23)

**Decision for source ISSUE-3: approve the narrow build-only completion proof.**
This review is independent of kernel builder `carplay.v851se.kernel`: the
reviewer `carplay.v851se.integration` read actual generated files and executed
read-only validators. **No device boot, firmware FIT, flash, root-medium,
external gadget module or real runtime CMA layout is approved.** Downstream
ISSUE-5 remains BLOCKED.

## Source identity and reproducible proof

- Kernel producer branch `work/v851se-kernel` at
  `3f69fc2796e046a8fc6ded1f373ad32f0ac2c811` (clean/pushed producer
  commit); source/reviewed validator `.ci/check-v851se-kernel-artifacts.py`
  at this exact kernel revision requires **59 Kconfig symbols**, notably
  `CONFIG_LOCALVERSION="-c2a"`. The older integration-branch validator checks
  only 58 settings and **was not** used for final 59-setting acceptance.
- Private guarded kernel output: `build/tmp/work/v851se_yunlian-oe-linux-musleabi/linux-sunxi/7.2.13+git/build/`
  under `/data/workspace/v851se-kernel-target-trial-20261120/`.
- Real `.config`: **92,133 bytes**, SHA-256
  `10f39d0d1d1c16775042d23fab2960338ec3b7599bd9493498532d96c12baa10`,
  **59/59** required flags PASS; Clang/LLD full-LTO, built-in MMC, GPIO I2C,
  CMA=16 MiB, MUSB and USB ACM/NCM confirmed in the resolved configuration.
- Real raw `arch/arm/boot/Image`: **8,381,348 bytes**, SHA-256
  `03c4c638a12b8cc629a5fdb6fb933e957816facd67fbc6f451437af6a2f99668`.
- Matching real `System.map`: **1,837,196 bytes**, SHA-256
  `a3564f61c4f469cfbb81ca005d4bf9d3979034910e9d42a0fd640d0a74f41221`.
- Real board recipe output
  `build/tmp/work/v851se_yunlian-oe-linux-musleabi/v851s3-dtb/git/build/v851se-yunlian.dtb`:
  **32,367 bytes**, SHA-256
  `454801f9ae4bb5eee6e2166cca2aa134d2c9339589b867f488770bf1dd45b544`.
- Actual `include/config/kernel.release` contains `7.2.13-c2a`, matched by
  `include/generated/utsrelease.h` (`UTS_RELEASE "7.2.13-c2a"`). The old first
  compile `7.2.13` artifacts must not be mixed with this module ABI.
- Source-target BitBake log
  `logs/kernel-image-j2-2h-psi60-20261123-005555.log` reports completed
  `linux-sunxi:do_compile` and **806/806** successful tasks; board DTB log
  `logs/board-dtb-j2-2h-psi60-20261123-004745.log` reports **821/821**.

Two independent `agent_session.py test` runs recorded exit code **0**:
`issue81-real-59-flag-four-artifact-64m-gate` executed the actual kernel
source's four-file validator (which includes the compiled DTB checker);
`issue81-real-kernel-four-sha-release-and-yocto-provenance` independently
verified all four exact SHA-256 values, `59/59` symbols, `kernel.release`,
`UTS_RELEASE`, both successful BitBake logs and absence of built external `.ko`.
These outputs were inspected in place without another Yocto, kernel or
hardware operation.

## Memory evidence and strictly unproven gates

- Compiled DTB and raw ARM Image/System.map contract **PASS**, physical DRAM
  `[0x40000000, 0x44000000)` = **64 MiB**. Provisional ARM Image load/entry
  `0x40008000`, uncompressed image end `0x408063a4`, mapped kernel+BSS end
  `0x40856b14`, provisional FDT at `0x43000000`; the latter does not overlap
  this kernel image footprint. Longest modelled contiguous unreserved gap:
  **41,587,948 bytes**. Optimistic 16 MiB CMA contiguous gap exists.
- `cma_top_candidate_fdt_overlap_possible=True`: the provisional FDT is at
  the **start** of the hypothetical top-16-MiB CMA candidate. Actual dynamic
  CMA allocation/location, bootloader-relocated FDT, other allocations and
  booted DTB remain **unmeasured**. This flag is **not** a proven collision.
- **No external CatPlay gadget `.ko`** was produced in this kernel build;
  five module ABIs/vermagic and AIC wireless modules still require separate
  target build and validation against `7.2.13-c2a`.
- No production FIT with complete load addresses, proven initrd/rootfs,
  EROFS/UBI/UBI-block MTD map, validated recovery path, working peripheral,
  device boot or flash evidence. Stock `/dev/ubiblock0_5` SquashFS and newer
  FIT/root references must not be conflated into an assumed root partition.
- The kernel is a **valid, source-matched build artifact**, not approved
  firmware. Keep frozen staging/canonical distribution/device unchanged.

**Recommended Rhizome review outcome:** approve ISSUE-3's stated *build*
acceptance only; independently retain ISSUE-5 blocked pending real external
module ABI, FIT/root/MTD, complete CMA/FDT runtime and recovery proofs.
