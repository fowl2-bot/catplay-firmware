# Yocto layer for CatPlay (Carplay2Air)

Current verified status and evidence boundaries: [STATUS.md](STATUS.md).

Yocto version: scarthgap  
Depdendencies:  
- meta-clang@scarthgap
- meta-freescale@scarthgap
- meta-openembedded@scarthgap
- openembedded-core@scarthgap
- bitbake@yocto-5.0.10

## V851SE Yunlian port and reference sources

Before adding diagnostics or porting the board, consult the [pinned vendor BSP / prior-art source lock](docs/V851SE-REFERENCE-LOCK.md), [research inventory](docs/V851SE-BSP-PRIOR-ART.md), [backup/recovery safety gate](docs/V851SE-BACKUP-RECOVERY.md), and [19 November offline follow-up](docs/V851SE-OFFLINE-RESEARCH-2026-11-19.md). The V851SE experimental port is **build-only**: flashing and NAND writes are not authorised.

## V851SE parallel port streams

Five build-only workstreams and their Git mailbox protocol: [coordination and handoffs](docs/agents/v851se/COORDINATION.md). Work branches are intentionally independent; do not merge full upstream reference trees or attempt device operations.

## Flashing tools

Run the flasher scripts with `pipx run wizard.py` (or `uv run wizard.py`). Dependencies are installed automatically. See `docs/` for device guides.
