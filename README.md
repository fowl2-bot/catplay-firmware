# Yocto layer for CatPlay (Carplay2Air)
  
Yocto version: scarthgap  
Depdendencies:  
- meta-clang@scarthgap
- meta-freescale@scarthgap
- meta-openembedded@scarthgap
- openembedded-core@scarthgap
- bitbake@yocto-5.0.10

## V851SE Yunlian port and reference sources

Before adding diagnostics or porting the board, consult the [pinned vendor BSP / prior-art source lock](docs/V851SE-REFERENCE-LOCK.md), [research inventory](docs/V851SE-BSP-PRIOR-ART.md), and [backup/recovery safety gate](docs/V851SE-BACKUP-RECOVERY.md). The V851SE experimental port is **build-only**: flashing and NAND writes are not authorised.

## Flashing tools

Run the flasher scripts with `pipx run wizard.py` (or `uv run wizard.py`). Dependencies are installed automatically. See `docs/` for device guides.
