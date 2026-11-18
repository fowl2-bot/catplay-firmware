#!/usr/bin/env python3
"""Check that the V851SE Rust target matches the pinned Cortex-A7 Yocto tune.

Uses the pinned OE-Core class functions themselves, not hand-waved ABI claims.
This is metadata validation only; a real BitBake libstd-rs compile must follow.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
MACHINE = ROOT / 'meta-sunxi/conf/machine/v851se-yunlian.conf'


def overrides(machine_text: str) -> list[str]:
    match = re.search(r'^MACHINEOVERRIDES\s*=\s*"([^"]+)"$', machine_text, re.M)
    if not match:
        raise ValueError('V851SE machine overrides assignment missing')
    return match.group(1).replace('${MACHINE}', 'v851se-yunlian').split(':')


def function(source: str, name: str) -> str:
    lines = source.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if line.startswith('def ' + name + '(')), None)
    if start is None:
        raise ValueError('Missing pinned OE-Core function ' + name)
    stop = next((i for i in range(start + 1, len(lines)) if lines[i].strip() and
                 not lines[i][0].isspace() and not lines[i].lstrip().startswith('#')), len(lines))
    return ''.join(lines[start:stop])


class Data:
    def __init__(self, values: dict[str, str]):
        self.values = values

    def getVar(self, name: str) -> str:
        return self.values.get(name, '')


def test_pinned_rust_class(core: Path, override_list: list[str]) -> tuple[str, list[str]]:
    common = (core / 'meta/classes-recipe/rust-common.bbclass').read_text()
    config = (core / 'meta/classes-recipe/rust-target-config.bbclass').read_text()
    tune = (core / 'meta/conf/machine/include/arm/armv7a/tune-cortexa7.inc').read_text()
    if 'MACHINEOVERRIDES =. "${@bb.utils.contains(\'TUNE_FEATURES\', \'cortexa7\', \'armv7ve:\'' not in tune:
        raise AssertionError('Pinned Cortex-A7 tune no longer supplies armv7ve override')
    ns = dict(
        oe=SimpleNamespace(rust=SimpleNamespace(arch_to_rust_arch=lambda arch: arch)),
        bb=SimpleNamespace(utils=SimpleNamespace(contains=lambda var, needle, yes, no, d:
            yes if needle in d.getVar(var).split() else no)),
    )
    for source, name in ((common, 'target_is_armv7'), (common, 'rust_base_triple'),
                         (config, 'llvm_features_from_tune')):
        exec(compile(function(source, name), str(core) + ':' + name, 'exec'), ns)
    d = Data({'TARGET_ARCH': 'arm', 'TARGET_VENDOR': '-oe', 'TARGET_OS': 'linux-musleabi',
              'TARGET_FPU': 'hard', 'MACHINEOVERRIDES': ':'.join(override_list),
              'TUNE_FEATURES': 'arm vfp cortexa7 neon thumb callconvention-hard',
              'ARM_THUMB_OPT': 'thumb'})
    d.values['TARGET_ARCH'] = 'arm'
    if not ns['target_is_armv7'](d):
        raise AssertionError('Pinned rust-common still rejects V851SE as ARMv7')
    triple = ns['rust_base_triple'](d, 'TARGET')
    features = ns['llvm_features_from_tune'](d)
    if triple != 'armv7-oe-linux-musleabihf':
        raise AssertionError('Wrong pinned Rust triple: ' + triple)
    if not {'+v7', '+thumb2', '+thumb-mode', '+neon'}.issubset(set(features)):
        raise AssertionError('Missing LLVM ARMv7/Thumb-2/NEON flags: ' + ','.join(features))
    return triple, features


def check(core: Path | None, require_source: bool = False) -> None:
    names = overrides(MACHINE.read_text())
    if 'armv7ve' not in names or 'v851se' not in names or 'v851s3-aic8800d80' in names:
        raise AssertionError('V851SE machine must preserve armv7ve and exclude reference PCB')
    if core and (core / 'meta/classes-recipe/rust-common.bbclass').is_file():
        triple, features = test_pinned_rust_class(core, names)
        print('V851SE pinned OE-Core Rust target PASS: ' + triple + ' features=' + ','.join(features))
    elif require_source:
        raise FileNotFoundError('Pinned OE-Core submodule is required for Rust target verification')
    else:
        print('V851SE Rust metadata PASS; OE-Core unavailable, pinned implementation not checked')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--oe-core', type=Path, default=ROOT / 'openembedded-core')
    parser.add_argument('--require-source', action='store_true')
    args = parser.parse_args()
    check(args.oe_core, args.require_source)
