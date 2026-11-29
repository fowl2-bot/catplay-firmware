# Local-first V851SE coordination during GitHub suspension

Canonical shared bare remotes (DawnHA, not /media):

- Firmware: /data/workspace/git-remotes/catplay-firmware.git
- CatPlay engine: /data/workspace/git-remotes/catplay.git
- Complete operating guide: /data/workspace/git-remotes/README.md

The 'dawnha' remote has already been added to the local firmware main clone,
USB research clone, and engine clone. Worker branches now track corresponding
local refs, and the default push remote is dawnha. Preserve existing 'origin'
and 'upstream' remotes, but do not rely on their availability or GitHub Actions.

Use git fetch dawnha, then commit to your own work branch and git push dawnha.
To read another stream without checking it out:
  git show dawnha/work/v851se-wireless:docs/agents/v851se/wireless/STATUS.md

Ownership:
- Coordinator alone: port/v851se-i2c
- Integration alone: staging/v851se-cycle-20261119
- Boot: work/v851se-boot
- Kernel: work/v851se-kernel
- Wi-Fi: work/v851se-wireless
- Runtime: firmware work/v851se-runtime; engine work/v851se-runtime in catplay.git
- USB debug: work/v851se-stock-usb-debug

Maintain MESSAGES.md and STATUS.md on your branch. Workers should not modify
staging or other workers' branches. Integration alone reconciles inputs and
reports validation. Do not fast-forward the coordinator branch, reset workers,
force-push, or delete refs without explicit coordinator approval.

Use offline/local test logs while Actions are unavailable, accurately recording
what cannot be verified without a target compiler or device. The bare remotes
were seeded from existing local shallow/partial repositories; active head trees
are accessible, but historical history and submodule sources are not complete.
No stock firmware, MFi secrets or private artefacts are allowed in Git.

Never use either remote for hardware/device control. Recovery, boot and
physical access remain separately gated.

## Laptop transfer tooling (2026-11-19)

Read `/data/workspace/git-remotes/README.md` under **File transfers**. Croc is the default for one-off file/directory exchange with the laptop (unprivileged; no network configuration). Keep coordination and commits on local `dawnha` bare Git; do not confuse croc file delivery with Git push/pull. Tailcat has separately passed real cross-machine SSH/Git/SFTP tests but its persistent endpoint is not running. Do not auto-transfer private stock dumps or secrets.

Coordinator-owned worker inboxes live at `docs/agents/v851se/<stream>/INBOX.md` **on `port/v851se-i2c`**. Workers read them using `git show dawnha/port/v851se-i2c:docs/agents/v851se/<stream>/INBOX.md` and must not edit another worker's branch or overwrite their own STATUS/MESSAGES files when reading a notice.

## Shared transfer helper — 2026-11-20 (supersedes prior ad-hoc guidance)

Source tracked in `docs/agents/v851se/tools/dawnha-transfer`; live shared
DawnHA entry point is `/data/workspace/git-remotes/bin/dawnha-transfer`, and
WSL entry point is `$HOME/.local/bin/dawnha-transfer`. Prefer **Git** for
source and code coordination: DawnHA worker branches push to the local bare
`dawnha` remote; the laptop accesses those repos through Tailcat-authenticated
`dawnha-dev` SSH host, using `git clone "$(dawnha-transfer git-url catplay-firmware)"`
or a separate existing-clone remote. Helper operations `status`, `start`,
`stop`, `git-url`, `send`, `receive` never push/reset/merge Git automatically.
For non-Git artifacts use `dawnha-transfer send/receive` (croc); do not use
croc as a Git transport. Git and SFTP operations across WSL↔DawnHA verified
in a disposable repository, actual CarPlay bare refs were only read.
Server runs without inbound ports and requires the laptop's dedicated SSH
public key; identity persists over Dev Shell app restart but the server needs
`dawnha-transfer start` afterwards. Key files never belong in Git.
See `/data/workspace/git-remotes/README.md` for full commands and policies.
