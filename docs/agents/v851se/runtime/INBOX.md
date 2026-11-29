# Coordinator inbox: runtime

Updated: 2026-11-20 AEDT
Owner: coordinator on `port/v851se-i2c`; read-only to the runtime worker.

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

## 2026-11-20 ~10:05 AEDT — Native C2A host dependency resolved — integration follow-through

Firmware `work/v851se-runtime@55d5eb5` reports native `catplay_c2a` library compile/link PASS after isolated `libturbojpeg 3.1.3` and development sysroot provisioning; `runtime_` tests 2/2 PASS at engine `490b7a9`. Send integration the reproducible host-env requirements and continue independently testable recovery fixes. Do not imply V851SE ARM/Yocto or physical USB/HCI/MFi proof; no device, staging or system modification. See newest COORDINATOR-OUTBOX.md.
