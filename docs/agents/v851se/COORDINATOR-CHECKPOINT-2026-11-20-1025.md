# V851SE coordinator checkpoint — 2026-11-20 10:25 AEDT

Coordinator examined authoritative DawnHA bare Git refs only; no laptop/dongle/hardware operations, staging/peer edits or private firmware access.

- USB `4801cae`: first local Windows experiment at ~00:55 recovered as safe stock `id`-missing preflight abort; **no gadget changes** and full 385-byte descriptors preserved. User then requested second experiment directly in USB session. Corrected target preflight and `setsid`, 94/94 offline tests, launched detached Windows second run at ~10:12; remote tunnel dropped. **Second result unknown** until worker retrieves `g1-*-next-g1*` Windows logs. **No third launch**. Physical replug only if necessary after host evidence.
- Kernel `89c386e`: user-approved build-only, isolated single-thread attempt announced to coordinator before start. Scratch initially <=70 GiB, keep /data >=50 GiB free; memory pressure guard, no cgroup/root/HAOS changes. No generated real kernel outputs yet reported. Integration to avoid duplicate heavy build and await precise blockers/artifacts.
- Integration disposable `cc889eb`: 498 host/fixture passed, 2 expected skips; source rootless `quiet` policy remains nonbootable pending actual root medium. Staging `963ee54` unchanged. Full OE-Core/BitBake/Clang/Rust target ABI, production FIT/rootfs, CMA and recovery unresolved.
- Runtime firmware `55d5eb5`, engine `490b7a9`: native host `libturbojpeg` provisioning unblocked `catplay_c2a` compile/link and 2/2 targeted runtime tests, no target proof. Wireless `866e9e4`, boot `2920d00` unchanged from prior check.

No NAND/FEL/flash/stock persistence, release or promotion approvals.
