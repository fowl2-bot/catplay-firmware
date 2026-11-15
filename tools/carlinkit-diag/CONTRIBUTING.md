# Contributing / research rules

This repository contains **read-only tools and offline research prototypes** for investigating two different CarlinKit devices. It is not a source of installable firmware.

- Do not commit manufacturer firmware images, extracted proprietary payloads, private keys, raw device dumps or captures. Use checksums and minimal metadata instead.
- Keep destructive operations (flash, reboot, reset, recovery-mode commands, USB reconfiguration) out of default diagnostics and clearly separate any future experiments.
- Add tests using synthetic fixtures; CI has **no physical dongles**.
- Device reports include serial numbers by design. Review reports before publishing them, and keep session captures outside Git unless intentionally sanitised.
- Do not interpret an AX1800M NOR firmware build as compatible with the older AX1800 NAND board.
- Distinguish observed evidence, interpretation and hypotheses in documentation and PRs.
- Prefer reversible experiments and document a recovery path before any on-device write.

No license has been selected yet; obtain the repository owner's decision before treating this as a reusable licensed package.
