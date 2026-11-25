#!/usr/bin/env python3
"""Validate direct Kbuild outputs without claiming BitBake package evidence."""
import hashlib
from pathlib import Path
import re
import subprocess
import sys

root, kernel, readelf = map(Path, sys.argv[1:])
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools/v851se-wireless'))
from check_module_abi import verify_arm_elf, parse_modinfo, EXPECTED_MODULES

release = (kernel / 'include/config/kernel.release').read_text().strip()
assert release == '7.2.13-c2a'
paths = list(root.rglob('*.ko'))
assert len(paths) == 3 and {p.name for p in paths} == EXPECTED_MODULES
for p in sorted(paths):
    header = subprocess.check_output([str(readelf), '-h', str(p)], text=True)
    verify_arm_elf(header, p.name)
    assert re.search(r'Flags:.*Version5 EABI, soft-float ABI', header)
    fields = parse_modinfo(subprocess.check_output([str(readelf), '-p', '.modinfo', str(p)], text=True), p.name)
    assert fields['vermagic'].split() == [release, 'ARMv7', 'p2v8']
    assert fields['name'] == p.stem
    assert fields['depends'] == ('aic8800_bsp' if p.stem == 'aic8800_fdrv' else '')
    print(p.name, p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
    if p.stem == 'aic8800_fdrv':
        symbols = subprocess.check_output([str(readelf), '-Ws', str(p)], text=True)
        for symbol in ('get_sdio_func', 'aicbsp_set_subsys'):
            assert re.search(r'\bUND\s+' + symbol + r'\s*$', symbols, re.M), symbol
symvers = [line.split() for line in (root / 'Module.symvers').read_text().splitlines()]
for name in ('get_sdio_func', 'aicbsp_set_subsys'):
    entries = [row for row in symvers if len(row) >= 4 and row[1] == name]
    assert len(entries) == 1 and entries[0][2] == 'aic8800_bsp/aic8800_bsp' and entries[0][3].startswith('EXPORT_SYMBOL')
for name, expected in [('.config','10f39d0d1d1c16775042d23fab2960338ec3b7599bd9493498532d96c12baa10'),('Module.symvers','4b2ca735531767419dde992fdae3b70866e67734c7263a5f2d1b8e90bc0a9a48')]:
    assert hashlib.sha256((kernel / name).read_bytes()).hexdigest() == expected
print('Direct Kbuild ABI checks PASS; no package/install or runtime claim')
