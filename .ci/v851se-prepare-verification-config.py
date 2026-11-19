#!/usr/bin/env python3
"""Create isolated V851SE CI BitBake configuration retaining kernel/boot evidence.

The distro inherits rm_work and normally removes full recipe workdirs after
packaging. Only the two private build workdirs needed by compiled-artifact
checks are retained. They MUST NOT be publicly staged or uploaded.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil

KEEP = ('linux-sunxi', 'u-boot')
CONF = 'RM_WORK_EXCLUDE:append = " linux-sunxi u-boot"'


def prepare(source: Path, destination: Path) -> None:
    if destination.resolve() == source.resolve():
        raise ValueError('cannot mutate source BitBake configuration')
    if destination.exists() and any(destination.iterdir()):
        raise ValueError('destination already has files; refusing to overwrite')
    destination.mkdir(parents=True, exist_ok=True)
    for name in ('local.conf', 'bblayers.conf'):
        original = source / name
        if not original.is_file():
            raise ValueError('missing source BitBake configuration ' + name)
        shutil.copyfile(original, destination / name)
    original = (destination / 'local.conf').read_text()
    if 'RM_WORK_EXCLUDE' in original:
        raise ValueError('source local.conf already alters rm_work exclusions')
    (destination / 'local.conf').write_text(original.rstrip('\n') + '\n\n'
        + '# V851SE CI only: retain real compiled .config/Image/System.map/SPL\n'
        + CONF + '\n')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--destination', type=Path, required=True)
    args = p.parse_args()
    prepare(args.source, args.destination)
    print('V851SE CI config: retained exactly linux-sunxi and u-boot build evidence (private)')
