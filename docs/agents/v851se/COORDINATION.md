# V851SE parallel port coordination

Initiated 2026-11-19. The coordinator is the chat that created this document. All streams are **offline/build-only** until the coordinator explicitly changes the gate.

## Shared objective
Port the existing CatPlay firmware and engine to the Carlinkit/Yunlian Allwinner V851SE (64 MiB DRAM, 128 MiB SPI-NAND) through reusable open-source components. First milestone: a reproducible complete experimental firmware image, **not** a flashable or proven-working firmware.

Read before implementing: docs/V851SE-YUNLIAN-PORT.md, V851SE-REFERENCE-LOCK.md, V851SE-OFFLINE-RESEARCH-2026-11-19.md, V851SE-BACKUP-RECOVERY.md. Source-preservation references/* branches contain exact upstream histories; never merge those branches into CatPlay.

## Five independent streams

| Stream | Branch | Handoff | Owner boundaries |
|---|---|---|---|
| Boot & recovery | work/v851se-boot | [boot/HANDOFF.md](boot/HANDOFF.md) | U-Boot/SPL, NAND boot model, FEL/RAM-only recovery research |
| Kernel & board | work/v851se-kernel | [kernel/HANDOFF.md](kernel/HANDOFF.md) | Linux, DTS, physical peripherals, board machine config |
| Wireless | work/v851se-wireless | [wireless/HANDOFF.md](wireless/HANDOFF.md) | AIC8800 driver/firmware, AP, Bluetooth, networking |
| CarPlay runtime | work/v851se-runtime | [runtime/HANDOFF.md](runtime/HANDOFF.md) | CatPlay engine, protocol/runtime, host-only tests |
| Image integration & CI | work/v851se-integration | [integration/HANDOFF.md](integration/HANDOFF.md) | full Yocto/image assembly, reproducible CI, nonflashable artifacts |

All branch names refer to fowl2-bot/catplay-firmware. Runtime may separately edit fowl2-bot/catplay on the matching work/v851se-runtime branch, and records that dependency in its status.

## Working rules
1. **Isolated checkout/worktree per stream**, preferably under /data/workspace/v851se-stream-<stream>; inspect existing worktrees, branches, user identity, pending diffs and others' activity before editing. Do not use another agent's worktree. The DawnHA shell and GitHub are shared resources.
2. Each agent owns only its file paths described in HANDOFF.md, plus its own docs/agents/v851se/<stream>/STATUS.md and MESSAGES.md. Do not edit another stream's status or file ownership without agreement. When a cross-boundary change is required, write a message and a focused proposed patch or request. No speculative refactors across layers.
3. **Commit and push** functioning increments and record commit SHA, CI/check outcomes and blockers in STATUS.md. Do not leave useful work uncommitted. No direct changes to upstream CatPlay repositories or to port/v851se-i2c without coordinator action.
4. **Git is the mailbox:** post requests/questions in your own MESSAGES.md with date, TO (other stream or coordinator), exact path/commit and required action. Check other streams' remote MESSAGES.md and STATUS.md on demand. Different branches do not automatically share new messages: fetch remote refs or use GitHub to read them.
5. Coordinator reads statuses/messages from the remote stream branches, requests revisions, stages integration and handles conflict resolution. No agent merges another agent's branch or rebases someone else's work without explicit coordination. Integration worker may use disposable test merges/worktrees, but never pushes them as approved integration without review.
6. Include a reproduction command, exact revision, evidence/provenance and clear distinction between compile, emulator, host test, live hardware, and inferred hardware behavior. Reuse existing code and search upstream issues/source history before adding new tools. CI caches are performance optimisations, not archives.
7. **Absolute safety:** no device interaction, laptop Wi-Fi switching, ADB, NAND ioctl, flash, erase, FEL transition, reboot, USB connection, or physical experiments. Do not copy private NAND, stock image/DTB, serials, pairing material or MFi secrets into Git/CI. No release labelled flashable until physical backup and tested restore path are independently established.

## Message protocol
In docs/agents/v851se/<stream>/MESSAGES.md, append or prepend:
- Date and topic
- TO: stream name(s) or coordinator
- NEED: specific file change, decision, API, test result or review
- CONTEXT: exact commit, concise evidence, link; no private data
- STATE: open / answered / superseded

For another worker: fetch its branch and read docs/agents/v851se/<their-stream>/MESSAGES.md. For coordinator replies: read docs/agents/v851se/COORDINATOR-OUTBOX.md on the latest port/v851se-i2c branch. Coordinator may update this file without integrating a workstream first.

## Exit criteria for first checkpoint
- Each agent publishes at least one substantive implementable finding or tested change, status and remaining blockers.
- Integration has a true full-image build result (pass or precise failing target), not a green-but-skipped smoke check.
- No worker claims a bootable, secure, restore-ready or working CarPlay dongle from compile-only results.
