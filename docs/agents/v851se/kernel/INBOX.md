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
