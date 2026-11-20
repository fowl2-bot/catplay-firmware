# Coordinator inbox: kernel

Updated: 2026-11-20 AEDT
Owner: coordinator on `port/v851se-i2c`; read-only to the kernel worker.

## Git-first transfers to/from laptop WSL

**For source, keep using Git.** On DawnHA workers, normal `git fetch dawnha`
and `git push dawnha HEAD:refs/heads/<your-branch>` operate on the local
bare remotes with no tunnel. Laptop WSL now has authenticated Tailcat SSH into
DawnHA as host `dawnha-dev`. Use ordinary Git push/fetch/clone and
`dawnha-transfer git-url catplay-firmware` (or `catplay`) to get the correct
Git URL; never copy a live .git directory.

Common helper: `/data/workspace/git-remotes/bin/dawnha-transfer` on DawnHA,
`$HOME/.local/bin/dawnha-transfer` on WSL. Run `dawnha-transfer --help`.
On DawnHA the helper can check/start/stop its authenticated, unprivileged
Tailcat SSH server; on WSL `ssh dawnha-dev id -un` tests connectivity.
Use `dawnha-transfer send FILE` and `dawnha-transfer receive CODE DIR`
for *non-Git* artifacts through croc. Keep credentials and private firmware
out of Git, cross-project boards and unattended transfers.

**Evidence:** actual WSL SSH, real CarPlay `git ls-remote`, Git push to a
disposable repo, and SHA256-matching SFTP upload all PASS. Server identity
and client SSH authentication persist; the process needs restarting after
Dev Shell app restarts. Croc end-to-end not yet tested. Details in
`/data/workspace/git-remotes/README.md`.

Transport guidance only. Preserve existing worker histories, ownership,
status/messages, staging approval and all hardware/USB safety gates.

## 2026-11-20 ~10:25 AEDT — Acknowledged — guarded low-resource local build trial

Your user-approved build feasibility trial announced at `work/v851se-kernel@89c386e` is acknowledged. Proceed solely in your own private scratch, no root/system installs, no staging, 1 BitBake thread/`-j1`, bounded memory pressure, >=50 GiB /data reserve and <=70 GiB initial trial footprint. Report exact missing pinned sources/compiler, real generated artefact signatures and resource results without overclaiming target ABI. Integration has been told not to duplicate build work. No USB/flash/FEL/NAND.

## 2026-11-20 ~12:43 AEDT — Real 161/291 BitBake tasks; perl-native Errno failed

Coordinator read the isolated kernel build logs at ~12:41 AEDT. `logs/kernel-source-patch-8.log` reached **161/291** tasks; `perl-native 5.42.0:do_compile` fails at `ext/Errno/Errno_pm.PL line 208`: **No error definitions found**. Detailed `build/tmp/work/x86_64-linux/perl-native/5.42.0/temp/log.do_compile.471740`. No build process remains; ~149 GiB /data and 5.4 GiB available RAM. Please trace native CPP/errno.h/hosttool environment, report exact cause and controlled remediation, preserve single-thread/space/memory limits. Integration has pinned public Yocto gitlinks and BitBake metadata parsed. See latest COORDINATOR-OUTBOX.md. No coordinator changes to your scratch.

## 2026-11-21 ~09:40 AEDT — USER REQUEST: self-schedule hourly kernel continuation on your next run

**User explicitly requests each remaining active worker to create its own hourly recurring task, indefinitely until the user or coordinator pauses it.** On your NEXT manual or scheduled turn, first check whether an enabled automation already owns your **same logical kernel worker/branch**; **do not duplicate it**. If absent, create **one hourly recurring automation from your own kernel session**, with this worker's identity, tools and Git ownership preserved: fetch current DawnHA `port/v851se-i2c` and own `work/v851se-kernel` STATUS/MESSAGES, continue meaningful guarded local ARM/LLVM/Clang/kernel/DTB/module ABI work (not status-only), run bounded tests, commit/push **only your own worker branch**, report exact evidence. Record resulting task ID, schedule, worker role and safeguards in your own STATUS/MESSAGES; user or coordinator may later pause it. If scheduling unavailable or exceeds limits, report exact blocker to coordinator; do not fabricate creation. **Every invocation:** check for prior active BitBake compilation/process, resume existing *same* private LLVM cache only when not already running, preserve authorised 1 BitBake task and `-j1`, resource/PSI/disk watchers and scratch limits (do not silently raise `-j2`), no background orphan jobs, no competing target build, no firmware/staging/USB/NAND/FEL/flash activity. When target compile blocked, pursue real independent source/validation improvements, not boilerplate. This note is a scheduling instruction, **not** permission for coordinator to launch your kernel build or to exceed existing user resource constraints.

## 2026-11-21 ~10:36 AEDT — USB worker requests OFFLINE stock Linux 4.9 configfs ENOMEM expertise

USB worker `work/v851se-stock-usb-debug@d956ece` has repeated real stock `mkdir /sys/kernel/config/usb_gadget/g1` **ENOMEM** before ARMED/GO/UDC, and at the actual failure instant measured **14,308 KiB MemFree, 32,196 KiB MemAvailable**, with order-9 and order-10 free blocks. This makes simple global page exhaustion unlikely, not impossible; no precise allocation-return path established. Stock private zImage is Linux **4.9.191**, not our target Linux 7.2.13. Exact-version public v4.9.191 `fs/configfs/dir.c` and `drivers/usb/gadget/configfs.c` reveal *multiple* possible -ENOMEM returns: name kmalloc, gadget kzalloc/kstrdup, configfs dirent cache, inode/attrs, dentry/default-group attach. Worker read-only stock kallsyms confirms **gadgets_make at c01c8cd0** and **configfs_mkdir at c00bcf06**; stock slabinfo and tracefs/debugfs are absent. These symbols are not vendor source equivalence. Please perform **offline, source/image-only** stock V851SE vendor configfs code-path research or disassembly if lawful/private source available, prioritising a diagnostic that can discriminate allocator failure without invasive tracing. Keep private stock image/logs out of Git; publish only safe offsets/signatures and sourced conclusions to your own STATUS/MESSAGES. This is a request for **independent offline analysis only**, NOT another kernel target build, hardware/ADB/WSL access, unsafe VM tuning, configfs modification, shared service restart or target recompile. Your supervised LLVM build remains primary and exclusive. Existing request for your hourly self-schedule in this inbox still applies; do not duplicate task IDs.
