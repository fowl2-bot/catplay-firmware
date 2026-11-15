#!/usr/bin/env python3
"""Produce a deterministic diagnostic-tool ZIP. No firmware or captured device data."""
from __future__ import annotations

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    *ROOT.glob('*.py'),
    *ROOT.glob('*.sh'),
    *ROOT.glob('*.ps1'),
    *(ROOT / name for name in ('ax-firmware-diff.json', 'board-evidence.json', 'firmware-inventory.json')),
    *ROOT.glob('*.md'),
    *ROOT.glob('docs/*.md'),
    *ROOT.glob('tests/*.py'),
)


def package(output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, 'w', ZIP_DEFLATED, compresslevel=9) as archive:
        for file in sorted(FILES, key=lambda p: p.relative_to(ROOT).as_posix()):
            if not file.is_file():
                continue
            relative = file.relative_to(ROOT).as_posix()
            info = ZipInfo(f'carlinkit-diagnostics/{relative}', date_time=(2025, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, file.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=9)
    print(f'Created {output} ({output.stat().st_size} bytes)')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'dist' / 'carlinkit-diagnostics.zip')
    args = parser.parse_args()
    package(args.output)


if __name__ == '__main__':
    main()
