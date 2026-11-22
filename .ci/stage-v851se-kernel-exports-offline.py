#!/usr/bin/env python3
"""Build an OFFLINE, explicitly non-Yocto, kernel module preflight staging bundle.

Read only pinned Linux kernel build + source and real Kbuild-generated exports;
write only into an owned output directory. It is NOT an official
STAGING_KERNEL_BUILDDIR and does not prove any external .ko can be loaded.
Official Yocto do_shared_workdir/do_compile_kernelmodules remain required.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

RELEASE = '7.2.13-c2a'


def required_file(path: Path) -> bytes:
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f'missing or empty real build file: {path}')
    return path.read_bytes()


def checked_release(build: Path) -> None:
    release = required_file(build / 'include/config/kernel.release').decode().strip()
    uts = required_file(build / 'include/generated/utsrelease.h').decode().strip()
    config = required_file(build / '.config')
    if release != RELEASE or uts != f'#define UTS_RELEASE "{RELEASE}"':
        raise ValueError(f'kernel release mismatch, got {release}')
    if b'CONFIG_MODULES=y\n' not in config or b'CONFIG_LOCALVERSION="-c2a"\n' not in config:
        raise ValueError('modules or correct literal localversion absent in real Kconfig')


def preprocess_module_linker_script(src: Path, build: Path, cpp: Path) -> bytes:
    if not cpp.is_file():
        raise ValueError('pinned cpp compiler path missing')
    cmd = [str(cpp), '-P', '-x', 'assembler-with-cpp', '-D__KERNEL__', '-D__ASSEMBLY__',
           '-include', str(build / 'include/generated/autoconf.h'),
           '-I' + str(build / 'arch/arm/include/generated'),
           '-I' + str(src / 'arch/arm/include'), '-I' + str(src / 'include'),
           '-I' + str(build / 'include/generated'), str(src / 'scripts/module.lds.S')]
    run = subprocess.run(cmd, capture_output=True, check=True, timeout=20)
    body = run.stdout
    if b'SECTIONS {' not in body or b'__ksymtab' not in body or b'/DISCARD/' not in body:
        raise ValueError('preprocessed module linker script missing expected sections')
    if b'#include' in body or b'MOD_SEPARATE_CODETAG_SECTIONS()' in body:
        raise ValueError('preprocessor left unexpanded kernel macros')
    return body


def offline_stage(build: Path, src: Path, exports: Path, cpp: Path, owned_output: Path) -> dict:
    build, src = build.resolve(strict=True), src.resolve(strict=True)
    checked_release(build)
    symvers = required_file(exports)
    if len(symvers.splitlines()) < 1000 or b'\tusb_gadget_unregister_driver\t' not in symvers:
        raise ValueError('real kernel exports not verified (too few or missing gadget symbols)')
    linker = preprocess_module_linker_script(src, build, cpp)
    if owned_output.exists():
        raise ValueError(f'refusing to overwrite an existing staging output: {owned_output}')
    if not owned_output.parent.is_dir():
        raise ValueError('owned staging parent directory must exist')
    with tempfile.TemporaryDirectory(prefix='v851se-offline-stage-', dir=owned_output.parent) as d:
        target = Path(d) / 'staging'
        target.mkdir()
        pairs = {
            '.config': '.config',
            'include/config/kernel.release': 'include/config/kernel.release',
            'include/config/auto.conf': 'include/config/auto.conf',
            'System.map': 'System.map-' + RELEASE,
        }
        for source, destination in pairs.items():
            output = target / destination
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(required_file(build / source))
        for rel in ('include/generated', 'arch/arm/include/generated', 'scripts/basic'):
            obj = build / rel
            if not obj.is_dir():
                raise ValueError(f'missing real generated kernel directory: {obj}')
            shutil.copytree(obj, target / rel)
        (target / 'kernel-abiversion').write_text(RELEASE + '\n')
        (target / 'kernel-localversion').write_text('-c2a\n')
        (target / 'Module.symvers').write_bytes(symvers)
        (target / 'scripts/module.lds').write_bytes(linker)
        # Explicitly record that this is *not* the Yocto task output.
        manifest = {
            'kind': 'OFFLINE_KBUILD_PREFLIGHT_ONLY_NOT_YOCTO_STAGING',
            'kernel_release': RELEASE,
            'symbols': len(symvers.splitlines()),
            'symvers_sha256': hashlib.sha256(symvers).hexdigest(),
            'config_sha256': hashlib.sha256(required_file(build / '.config')).hexdigest(),
            'source_build': str(build),
            'source_kernel_tree': str(src),
            'module_linker_script_sha256': hashlib.sha256(linker).hexdigest(),
            'missing_acceptance': ['official do_shared_workdir',
                                   'official do_compile_kernelmodules in-tree exports',
                                   'external CatPlay gadget .ko vermagic / package-split'],
        }
        (target / 'OFFLINE_STAGE_NOT_OFFICIAL.json').write_text(json.dumps(manifest, indent=2) + '\n')
        target.rename(owned_output)
    return manifest


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--kernel-build-dir', required=True, type=Path)
    p.add_argument('--kernel-source-dir', required=True, type=Path)
    p.add_argument('--real-module-symvers', required=True, type=Path)
    p.add_argument('--pinned-cpp', required=True, type=Path)
    p.add_argument('--owned-output-dir', required=True, type=Path)
    a = p.parse_args()
    try:
        print(json.dumps(offline_stage(a.kernel_build_dir, a.kernel_source_dir,
                                       a.real_module_symvers, a.pinned_cpp,
                                       a.owned_output_dir), indent=2))
    except (ValueError, OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        p.exit(1, f'BLOCKED: {e}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
