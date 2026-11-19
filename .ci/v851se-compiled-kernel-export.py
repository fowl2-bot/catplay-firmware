#!/usr/bin/env python3
"""Verify an actually compiled V851SE kernel/DTB exported from private CI.

No Image, module, FIT, stock firmware or raw NAND bytes are ever uploaded:
only this program's bounded, text-only JSON results enter build reports.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys

MACHINE = 'v851se-yunlian'


def select(root: Path) -> dict[str, Path]:
    """Reject absent/ambiguous builds rather than validate a stale image."""
    root = root.resolve(strict=True)
    candidates = sorted(root.glob('tmp*/work/**/linux-sunxi/*/build/.config'))
    if len(candidates) != 1:
        raise ValueError(f'expected one compiled linux-sunxi build/.config; found {len(candidates)}')
    config = candidates[0]
    build = config.parent
    selected = {
        'config': config,
        'image': build / 'arch/arm/boot/Image',
        'system_map': build / 'System.map',
    }
    dtbs = sorted(root.glob(f'tmp*/deploy/images/{MACHINE}/devicetree/{MACHINE}.dtb'))
    if len(dtbs) != 1:
        raise ValueError(f'expected one compiled standalone {MACHINE} DTB; found {len(dtbs)}')
    selected['dtb'] = dtbs[0]
    for name, path in selected.items():
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError(f'missing or escaping compiled kernel artifact: {name}')
    return selected


def inspect(root: Path) -> dict:
    files = select(root)
    path = Path(__file__).with_name('check-v851se-kernel-artifacts.py')
    spec = importlib.util.spec_from_file_location('v851se_kernel_artifact_contract', path)
    if spec is None or spec.loader is None:
        raise ValueError('cannot load pinned kernel contract validator')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = module.check(files['config'], files['image'], files['system_map'], files['dtb'])
    return {
        'status': 'VALIDATED COMPILED KERNEL/DTB — NOT HARDWARE TESTED',
        'machine': MACHINE,
        'contract': result,
        'sources': {name: path.relative_to(root.resolve()).as_posix() for name, path in files.items()},
        'limitations': [
            'No proof of actual boot, DMA/CMA allocation, peripheral operation, module loading or restore',
            'Unknown real FIT/initrd load and runtime layout; not flash-safe',
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    try:
        report = inspect(args.root)
    except (OSError, ValueError, AssertionError, KeyError) as error:
        report = {'status': 'FAILED COMPILED KERNEL/DTB CONTRACT', 'machine': MACHINE,
                  'error': str(error), 'not_flashable': True}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
    print(report['status'], file=sys.stderr)
    return 0 if report['status'].startswith('VALIDATED') else 1


if __name__ == '__main__':
    sys.exit(main())
