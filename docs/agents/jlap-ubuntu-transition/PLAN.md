# jLap Ubuntu Transition — Native Replacement Plan

| Field | Value |
|---|---|
| Status | **PLANNING ONLY — OFFLINE — NO CUTOVER** |
| Issue | catplay-firmware#417 (p1, offline) |
| Related | catplay-firmware#288 (Tailcat 0.8.0 rollout, blocked on jLap transition) |
| Date | 2026-11-30 |
| Scope | Replace jLap Windows operational tooling with Ubuntu-native equivalents |

## Purpose

jLap is offline mid-transition from Windows to Ubuntu. This document is the reviewed
offline plan for replacing the Windows USB/FEL/flashing/serial/task/Tailcat operational
stack with Ubuntu-native equivalents. It is authored from existing workspace artifacts
only; it does **not** authorize or perform cutover, hardware access, flashing, service
changes, or any operation on jLap or devLaptop.

## Hard Constraints

- **PLANNING ONLY.** No cutover, no hardware, no flashing, no dongle operations.
- **jLap/devLaptop untouched.** jLap is offline; devLaptop remains unchanged.
- **Offline except reading existing files.** No network discovery, no host probing, no
  service mutation.
- **No secrets/private backup paths in this doc.** Credentials, tokens, private keys,
  AP passphrases, MFi material, and private backup locations are intentionally omitted.
  Private backup locations referenced by source handoffs remain in their original
  private/approved locations; this plan refers to them only generically.
- **Windows Defender disposition is an operator decision.** This plan records the
  decision point; it does not dispose of the finding.

## Source Inputs (read-only)

| Input | Used for |
|---|---|
| `/data/workspace/catplay-nand-bringup/HANDOFF-LIVE.md` | Current dongle/tooling state, REBOOT_FEL pattern, jLap stage dirs, runner pattern, BT-fix chain context |
| `/data/workspace/catplay-nand-bringup/HANDOFF-CODEX.md` | Safety invariants, jLap/WSL/usbipd operational playbook, backup/approval boundaries |
| `/data/workspace/catplay-nand-bringup/phase3-flasher/out/jlap-admin.py` | Arbitrary elevated PowerShell over admin channel (base64 UTF-16LE EncodedCommand) |
| `/data/workspace/catplay-nand-bringup/phase3-flasher/out/push-to-jlap.py` | Chunked base64 file push + remote SHA-256 gate over admin channel |
| `/data/workspace/catplay-nand-bringup/phase3-flasher/out/btnand/btfix-chain-task.ps1` | ScheduledTask registration/poll/unregister wrapper |
| `/data/workspace/catplay-nand-bringup/phase3-flasher/out/btnand/btfix-chain-run.ps1` | Interactive runner: usbipd attach, WSL keepalive, invoke WSL bash script, log capture |
| `/data/workspace/catplay-nand-bringup/phase3-flasher/out/btnand/btfix-chain-wsl.sh` | WSL-side FEL chain proof using `xfel` |
| `/data/workspace/catplay-nand-bringup/phase3-flasher/out/gp2-explicit-recovery.ps1` | REBOOT_FEL COM4 ack + FEL enumeration/hold/reset pattern |
| `catplay-firmware` ISSUE #288 | Tailcat 0.8.0 rollout block/constraints, Windows-service scope re-evaluation |

## Current Windows Stack (baseline)

The current jLap flow, as evidenced by the source scripts/handoffs:

1. **Admin command transport:** `jlap-admin.py` encodes PowerShell as UTF-16LE base64 and
   executes it via `/data/workspace/git-remotes/bin/jlap admin powershell -NoProfile
   -EncodedCommand ...`, keeping EncodedCommand < 7500 chars.
2. **File staging:** `push-to-jlap.py` uploads local files in 2000-char base64 chunks via
   repeated admin EncodedCommand calls, writes a staging `.b64`, decodes remotely with
   `[Convert]::FromBase64String`, writes bytes, computes remote SHA-256 with
   `Get-FileHash`, and fails on mismatch (`HASH MISMATCH`).
3. **USB/FEL path:** Windows host sees `1f3a:efe8` on usbipd bus `2-4`; PowerShell runner
   starts a WSL keepalive, attaches with `usbipd attach --wsl --busid 2-4`, then runs
   `xfel` inside WSL Ubuntu-20.04 as root. Artifacts are staged under
   `C:\ProgramData\CatPlay\phase2-ro` and accessed from WSL via `/mnt/c/...`.
4. **Serial/COM4:** PowerShell/.NET `SerialPort` opens COM4, skips async
   `HEARTBEAT`/`CATPLAY_L3B_DIAG` chatter, sends commands, and matches reply prefixes.
   REBOOT_FEL sends `REBOOT_FEL`, expects `OK rebooting to fel`, polls usbipd for
   `1f3a:efe8` at `2-4`, then runs FEL diagnostics/recovery.
5. **Task orchestration:** WSL/usbipd cannot run reliably as `NT AUTHORITY\SYSTEM` through
   the admin channel; runners use `Register-ScheduledTask` as interactive `JLAP\fowlt`
   with `-LogonType Interactive -RunLevel Highest`, poll task state, tail logs, and
   unregister on completion.
6. **Tailcat on jLap:** ISSUE #288 records Tailcat jLap-side services as Windows services;
   rollout is blocked while jLap is offline and Windows-service scope must be
   re-evaluated after OS transition.

## (a) USB/FEL Native Path

### Current pattern

- `usbipd-win` owns USB device visibility on Windows; WSL2 does not get direct kernel USB
  ownership without usbipd attachment.
- Runners (`btfix-chain-run.ps1`, `gp2-explicit-recovery.ps1`, phase2 runners per
  handoffs) attach `1f3a:efe8` bus `2-4` to WSL, keep WSL alive, then invoke
  `xfel version/read32/write/write32/exec/reset`.
- Failure modes include usbipd attach races, WSL distro/user assumptions, SYSTEM-context
  restrictions, and USB/IP bulk transport errors.

### Ubuntu-native replacement

| Concern | Windows/current | Ubuntu-native plan |
|---|---|---|
| USB ownership | usbipd-win attach to WSL | Native host USB via libusb/usbfs; no usbipd/WSL hop |
| FEL tool | `xfel` inside WSL Ubuntu-20.04 | `xfel` native on jLap Ubuntu, or `sunxi-fel` where command parity is verified; standardize one primary tool and document command mapping |
| Permissions | Interactive Windows user + elevated task | `udev` rule granting a dedicated `felops`/`dialout`-style group access to `1f3a:efe8`; operators run as non-root member; root only for package/install |
| Device discovery | `usbipd list` regex for bus `2-4` | `lsusb -d 1f3a:efe8`, `/dev/bus/usb/*/*`, or `udevadm info`; scripts identify by VID:PID and optional serial/bus topology, not hardcoded Windows busid |
| FEL readiness | `xfel version` loop after attach | `xfel version` loop directly after USB enumeration; capture stderr/stdout to journald/log file |
| Recovery | `REBOOT_FEL` + usbipd poll + `xfel reset` | Same logical sequence over native serial + native USB enumeration; no usbipd detach/attach |

### Design details

- **Primary tool choice:** Keep `xfel` as the primary FEL implementation if the existing
  scripts and operator muscle memory depend on its CLI; evaluate `sunxi-fel` as a
  compatibility fallback. Before any future execution, produce a command-parity matrix
  (`version`, `read32/write32`, `read/write`, `exec`, `reset`, bulk transfer behavior,
  error codes). Do not silently switch tools.
- **udev rule (planned):** Install a rule matching `ATTR{idVendor}=="1f3a"` and
  `ATTR{idProduct}=="efe8"` (and any validated recovery VID:PID variants) that sets group
  ownership/mode for authorized operators. Keep rule under version control in a future
  infra/config repo or this repo's ops docs; do not embed secrets.
- **Process model:** FEL operations run as a normal user in a dedicated systemd oneshot
  or operator-invoked script. No `wsl.exe`, no ScheduledTask, no PowerShell keepalive.
- **Logging:** Capture command transcripts to a dedicated log directory with timestamps
  and SHA-256s of transferred artifacts; optionally also `journalctl -t catplay-fel`.
- **Risk control:** Preserve the existing "no raw destructive SPI opcodes / no secure
  storage writes" invariants from HANDOFF-CODEX in any future Ubuntu FEL scripts.

### Acceptance criteria for future implementation (not executed now)

- `xfel version` succeeds natively on Ubuntu against a test FEL device without usbipd.
- A non-root authorized user can run the FEL probe path through udev-managed permissions.
- REBOOT_FEL-to-enumeration flow works without Windows bus IDs.

## (b) Serial/COM4 Replacement

### Current pattern

- Device serial is exposed as Windows `COM4`.
- PowerShell uses `[System.IO.Ports.SerialPort]`, `ReadLine`/`WriteLine`, skips async
  HEARTBEAT/DIAG chatter, matches reply prefixes.
- `jlap-admin.py` can also drive remote PowerShell; it is convenient but couples simple
  serial actions to a privileged Windows admin transport.

### Ubuntu-native replacement

| Concern | Windows/current | Ubuntu-native plan |
|---|---|---|
| Device node | `COM4` | `/dev/serial/by-id/...` preferred; fallback `/dev/ttyACM0` or `/dev/ttyUSB*` with udev rule |
| Access | Windows SerialPort API | `pyserial` directly on Linux device node |
| Privilege | Often via admin/task context | `dialout`/`tty` group membership or udev ACL for dedicated operator group |
| Line handling | `ReadLine`, CRLF, skip HEARTBEAT/DIAG | Same logical parser in Python: tolerate CRLF/LF, ignore async HEARTBEAT/DIAG, enforce reply-prefix deadlines |
| Remote use | `jlap-admin.py` + EncodedCommand | `ssh jlap ... python3 -m ...` or local script on jLap; no base64 PowerShell transport |

### Design details

- **Stable naming:** Add a udev rule that creates a stable symlink, e.g.
  `/dev/catplay-jlap-dongle`, based on USB VID:PID/serial/interface attributes of the
  diagnostic gadget. Scripts must accept an explicit device path override.
- **pyserial parity:** Keep the existing command/reply contract. A small shared Python
  helper should implement: open port, flush, write command + newline, read until reply
  prefix or timeout, ignore known async chatter, return structured result.
- **REBOOT_FEL:** Preserve the exact device command name and expected ack string
  `OK rebooting to fel` unless device firmware changes. After ack, close serial port and
  poll for FEL VID:PID via `lsusb`/pyusb/sysfs.
- **Safety:** Serial commands that trigger reboot/FEL/reset remain operator-confirmed,
  logged, and idempotency-aware. No blind retries that could race with FEL re-enumeration.

## (c) SSH/SCP Replacement for PowerShell Base64 Staging + SHA256 Gate

### Current pattern

- `push-to-jlap.py` sends 2000-char base64 chunks through admin PowerShell, decodes on
  Windows, writes target file, computes `Get-FileHash -Algorithm SHA256`, compares to
  local SHA-256.
- `jlap-admin.py` runs arbitrary PowerShell for remote file ops and task control.

### Ubuntu-native replacement

| Concern | Windows/current | Ubuntu-native plan |
|---|---|---|
| File transfer | Chunked base64 over EncodedCommand | `scp -C`/`sftp` for simple files; `rsync -az --partial --inplace` or `rsync --append-verify` style as appropriate for large/resumable transfers over SSH |
| Integrity gate | Remote `Get-FileHash` compared to local SHA-256 | `sha256sum` on remote and local; fail closed on mismatch; retain a manifest file for multi-artifact pushes |
| Remote command | `jlap admin powershell -EncodedCommand ...` | `ssh` with explicit command argv; no shell-quoted opaque blobs except where unavoidable |
| Staging path | `C:\ProgramData\CatPlay\...` | `/var/lib/catplay/stage/...` or `/srv/catplay/stage/...` with owned permissions; tmp + atomic rename |
| Encoding limits | 7500-char EncodedCommand limit | Not applicable; native file transfer |

### Design details

- **Canonical push flow:**
  1. Compute local SHA-256 and size.
  2. Create remote staging dir with restrictive permissions.
  3. Transfer to `target.tmp` (scp/rsync).
  4. Compute remote SHA-256.
  5. Compare; on match, atomic `mv target.tmp target`; on mismatch, remove temp and fail.
  6. Emit a machine-readable receipt (path, sha256, size, timestamp, operator).
- **Large artifacts:** For big FIT/flasher/rootfs artifacts, prefer `rsync` over chunked
  base64. The old base64 path existed because admin PowerShell was the transport; that
  constraint disappears on Ubuntu.
- **No secret material in command lines:** Paths/SHAs are fine; credentials/tokens/keys
  must not be passed as argv. Use SSH keys/agent and file permissions.
- **jlap-admin.py retirement:** Replace with narrow SSH wrappers/scripts for specific
  operations rather than a generic "run arbitrary remote PowerShell" equivalent. If a
  generic remote-exec helper remains, it should log commands, refuse secret-bearing args,
  and have an explicit operator confirmation mode for consequential actions.

## (d) ScheduledTask Runner Pattern -> systemd Units/Timers

### Current pattern

- `btfix-chain-task.ps1` registers `CatPlay-BTFixChain1` as interactive `JLAP\fowlt`,
  runs `btfix-chain-run.ps1`, polls for completion, tails log, unregisters.
- Runner starts WSL keepalive, checks usbipd attachment, runs WSL bash script, logs to
  files in the Windows stage dir.
- This pattern exists to work around WSL/usbipd/SYSTEM interactive limitations.

### Ubuntu-native replacement

| Windows ScheduledTask concept | systemd equivalent | Notes |
|---|---|---|
| Registered task | `*.service` unit | Usually oneshot for run-to-completion jobs |
| Trigger / periodic run | `*.timer` unit | Use for periodic checks; avoid for hardware-destructive jobs |
| Interactive user `JLAP\fowlt` | `User=`/`Group=` service account or operator user | No interactive desktop session dependency |
| RunLevel Highest | `CapabilityBoundingSet=`/polkit/sudoers for narrow commands | Prefer least privilege; avoid full root where possible |
| Poll task state | `systemctl is-active`, `systemd-run --wait`, or service exit status | No polling loop over task scheduler state needed |
| Log tail | `journalctl -u <unit>` and file logs | Structured logs; include artifact hashes |
| Unregister on completion | oneshot + `RuntimeMaxSec=`/`TimeoutStartSec=`; transient `systemd-run` | Transient units for ad hoc runs |

### Design details

- **Unit layout (planned):**
  - `/etc/systemd/system/catplay-fel@.service` or specific named oneshot services for
    FEL/flash workflows.
  - `/etc/systemd/system/catplay-tailcat-*.service` for Tailcat components (see section e).
  - Optional timers only for safe monitoring/health checks, never for automatic flashing.
- **Safety defaults:** `ProtectSystem=strict`, `ProtectHome=read-only` or explicit paths,
  `PrivateTmp=yes`, `NoNewPrivileges=yes` where compatible, `WorkingDirectory=` set to a
  staging dir, `UMask=077`, `TimeoutStartSec=` bounded. Hardware-affecting services must
  not be enabled by default timer.
- **Ad hoc runs:** For operator-initiated jobs currently modeled as "register task, run,
  unregister", prefer `systemd-run --unit=... --wait --collect ...` or a simple shell
  script invoked over SSH. This removes scheduled-task lifecycle boilerplate.
- **Environment:** Replace PowerShell/WSL path translation with native Linux paths and
  explicit env files in `/etc/catplay/` (mode 0600) for non-secret config; secrets go
  through systemd credentials/secret files with restricted permissions, never in unit
  `Environment=` literals.

## (e) Tailcat Ubuntu Service Redeploy Design

### Current pattern / constraints

- ISSUE #288: Tailcat 0.8.0 rollout is explicitly authorized for production Tailcat
  maintenance, but blocked because jLap is offline during Ubuntu transition. jLap-side
  services currently run as Windows services; scope must be re-evaluated after OS
  transition.
- Required invariants from ISSUE #288: preserve working access, staged versioned paths,
  identities, and rollback. No dongle operations. Do not touch unreachable endpoints or
  switch hybrid addresses. devLaptop endpoints unaffected.
- The open Windows Defender finding on the jLap 0.8 staged binary is a migration risk
  input (section g).

### Ubuntu redeploy design

| Concern | Windows/current | Ubuntu-native plan |
|---|---|---|
| Service manager | Windows Services | systemd units (`Type=simple`/`notify`/`oneshot` as appropriate) |
| Versioned staging | Windows staged paths (per ISSUE #288) | `/opt/tailcat/releases/<version>/` immutable release dirs; `/opt/tailcat/current` symlink or explicit unit `ExecStart` pin |
| Config/state | Windows service config + host-local paths | `/etc/tailcat/` config, `/var/lib/tailcat/` state, `/var/log/tailcat/` or journald; preserve identities and keys with mode 0600/0700 |
| Rollback | Preserve rollback path/backup | Keep previous release dir intact; rollback = repoint symlink/update drop-in + `systemctl daemon-reload` + restart; retain last-known-good version record |
| Access preservation | Maintain working SSH/Git/access during rollout | Preflight checks before stop/start: active SSH session safety, host reachability, rollback artifacts present, service health command, explicit maintenance window |
| Observability | Windows service/event tooling | `journalctl -u tailcat-*`, health endpoint checks, `systemctl status`, structured logs |

### Design details

- **Release layout (planned):**
  - `/opt/tailcat/releases/0.8.0/` - staged, verified, immutable after verification.
  - `/opt/tailcat/releases/<prev>/` - retained rollback.
  - `/opt/tailcat/current` -> selected release (or versioned `ExecStart` in drop-in).
  - `/etc/tailcat/env` or credentials files - secrets outside release dirs.
- **Identity preservation:** Copy/migrate service identities, keys, and host-specific
  config as opaque files with checksum verification; never print them in logs or docs.
  Any identity rotation is out of scope and requires separate authorization.
- **Preflight before any future rollout:**
  - Verify host OS is Ubuntu target and systemd available.
  - Verify staged binary/package hash and provenance.
  - Verify previous version backup and rollback command.
  - Verify SSH/Git access path remains working from an independent session.
  - Verify devLaptop endpoints unaffected and not selected for mutation.
  - Resolve/record Defender finding disposition (section g).
- **Rollback:** One-command rollback to previous pinned release; no in-place overwrite of
  previous release. If health check fails after restart, automatically or manually execute
  rollback according to operator-approved runbook.
- **Boundary with ISSUE #288:** This plan provides the Ubuntu redeploy design; it does not
  lift ISSUE #288's block. ISSUE #288 remains blocked until jLap is back, preflight is
  satisfied, and rollout is explicitly re-authorized under the new host OS.

## (f) Preserving Windows devLaptop Access (Boundary)

devLaptop is **unchanged** and remains Windows-managed. The transition boundary is:

| Area | jLap (future Ubuntu) | devLaptop (Windows, unchanged) |
|---|---|---|
| OS/service manager | Ubuntu + systemd | Windows + existing service/task model |
| USB/FEL tooling | Native xfel/libusb/udev | Existing Windows/WSL workflow if still used locally; no dependency on jLap Windows stack |
| File transfer | SSH/scp/rsync | Existing Windows access patterns; SSH/SCP compatible from either side |
| Tailcat | Ubuntu systemd services after re-authorized redeploy | devLaptop endpoints unaffected; do not touch or switch hybrid addresses |
| Credentials/identity | New host-local secret storage with restricted perms | Existing approved Windows secret storage unchanged |
| Operations | jLap runbooks updated for Ubuntu | devLaptop runbooks unchanged unless separately reviewed |

### Boundary rules

- No cutover action may require simultaneous breaking changes on devLaptop.
- Any script that targets jLap must detect/declare target OS and refuse to run Windows
  assumptions against Ubuntu (and vice versa).
- Shared artifacts (FITs, images, hashes) remain OS-neutral; transport and service
  management are OS-specific.
- Documentation/runbooks should label commands as `jLap-Ubuntu` or `devLaptop-Windows`
  explicitly.

## (g) Migration Risk List and Operator Decisions

| Risk | Impact | Mitigation / plan | Owner/decision |
|---|---|---|---|
| jLap offline/incomplete Ubuntu install | Plan cannot be validated on-host | Keep plan offline; execute only after jLap returns and baseline inventory is captured | Operator |
| USB VID:PID/topology differs on Ubuntu | FEL scripts fail or target wrong device | Use VID:PID + udev stable symlink; require explicit device selection in scripts | Implementer + operator validation |
| `xfel` behavior differs native vs WSL | FEL/probe chain regressions | Command-parity matrix and dry-run probes on known-safe FEL state before any flash workflow | Implementer |
| Serial device name instability (`ttyACM0` renumbering) | Commands sent to wrong port | `/dev/serial/by-id` + explicit override + preflight identity check | Implementer |
| Privilege model mistakes (overbroad sudo/root) | Security and accidental destructive ops | Least-privilege udev groups; narrow sudoers; no generic root remote shell | Operator/security review |
| systemd service misconfiguration | Tailcat unavailable or fails to roll back | Versioned releases, preflight, health checks, rollback command, `systemctl` disable-by-default for destructive jobs | Operator + implementer |
| Loss of Windows ScheduledTask timing/interactive assumptions | Automation behaves differently | Convert only safe periodic checks to timers; hardware-affecting flows remain operator-invoked oneshot/systemd-run | Implementer |
| Secret handling regression during migration | Credential leak or service outage | No secrets in docs/scripts/argv; use SSH keys, file perms, systemd credentials; audit logs | Operator/security review |
| Private backup path leakage | Sensitive path disclosure | This plan omits private backup paths; future docs/scripts must keep them out of git and logs | All contributors |
| Tailcat identity/config drift on redeploy | Service cannot authenticate or loses state | Checksum-verified copy of identities/config/state; no rotation; rollback preserved | Operator |
| devLaptop boundary accidentally crossed | Unintended changes to Windows host | Explicit host labels; target-OS guardrails; ISSUE #288 constraint "devLaptop endpoints unaffected" | Implementer + reviewer |
| **Windows Defender finding on jLap 0.8 staged binary** | May block rollout, or may be moot after OS transition/rebuild | **Operator decision required; record disposition before any Tailcat 0.8 rollout on jLap.** Possible dispositions: (1) moot after clean Ubuntu redeploy from trusted build artifact - verify provenance/hash and close finding; (2) still relevant if same artifact is copied - remediate/replace artifact and document AV scan; (3) defer with explicit risk acceptance - not recommended for production rollout. Do not assume moot without evidence. | **Operator decision (record-only here)** |
| Hardware/state assumptions stale because jLap offline | Plan misses real host state | On return, capture baseline inventory: OS version, kernel, USB IDs, serial nodes, systemd state, Tailcat packages, AV/security tooling, network identities | Operator + implementer |

## Suggested Execution Phases (future, not authorized now)

1. **Baseline inventory (when jLap returns):** Capture OS/hardware/service/package state;
   confirm Ubuntu version, USB stack, serial devices, SSH access, and security tooling.
2. **Non-destructive tooling port:** Implement pyserial helper, SSH/scp+SHA256 wrapper,
   udev rules, and systemd unit templates in-repo; test with no hardware attached.
3. **FEL/serial dry run:** Validate native `xfel`/serial permissions and REBOOT_FEL
   enumeration on a safe, operator-approved bench session.
4. **Tailcat redeploy preflight:** Resolve Defender disposition, verify staged artifact
   provenance, confirm rollback, and obtain explicit rollout authorization per ISSUE #288.
5. **Cutover review:** Separate reviewed PR(s) per phase; no combined "big bang" cutover.

## Out of Scope

- Any live jLap/devLaptop operation.
- Any NAND/boot0/secure_storage write, FEL boot, or dongle flash.
- Any Tailcat production rollout or service restart.
- Credential migration, secret rotation, or backup artifact copying.
- Changing devLaptop configuration.

## Deliverable

This file is the offline planning deliverable for ISSUE #417. Implementation PRs should
reference this plan, keep the same safety invariants, and obtain explicit authorization
before any consequential host/hardware/service action.
