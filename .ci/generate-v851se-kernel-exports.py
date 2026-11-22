#!/usr/bin/env python3
"""Derive genuine kernel exports from existing built vmlinux.o without Yocto writes.

This does NOT replace Yocto do_shared_workdir, do_compile_kernelmodules,
or any real external gadget-module build. Source build tree is read-only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

EXPECTED_RELEASE = '7.2.13-c2a'
# Actual expected built-in API exports. Some sources invoke the header macro
# usb_gadget_register_driver(), whose *link* symbol is *_owner on Linux 7.2.
REQUIRED = {
    'class_create', 'sysfs_emit', 'sysfs_create_link',
    'usb_ep_alloc_request', 'usb_ep_autoconfig', 'usb_ep_disable',
    'usb_ep_free_request', 'usb_ep_queue',
    'usb_gadget_register_driver_owner', 'usb_gadget_unregister_driver',
    'usb_get_dev', 'usb_put_dev', 'usb_submit_urb', 'usb_kill_urb',
    'usb_role_switch_get', 'usb_role_switch_set_role',
}


def require_file(path: Path) -> bytes:
    if not path.is_file() or not path.stat().st_size:
        raise ValueError(f'required real kernel build artifact missing: {path}')
    return path.read_bytes()


def verify_symbols(data: bytes) -> int:
    names = set()
    for ln in data.decode('utf-8').splitlines():
        cols = ln.split('\t')
        if len(cols) < 4 or not cols[0].startswith('0x') or cols[2] != 'vmlinux':
            raise ValueError(f'not a genuine vmlinux symbol table line: {ln[:100]}')
        names.add(cols[1])
    if len(names) < 1000:
        raise ValueError(f'only {len(names)} exports: likely a partial or wrong kernel')
    if missing := REQUIRED - names:
        raise ValueError(f'expected gadget kernel exports unavailable: {sorted(missing)}')
    return len(names)


def generate(build: Path, out: Path) -> dict:
    build = build.resolve(strict=True)
    if require_file(build / 'include/config/kernel.release').decode().strip() != EXPECTED_RELEASE:
        raise ValueError(f'kernel.release is not {EXPECTED_RELEASE}')
    if b'CONFIG_MODULES=y\n' not in require_file(build / '.config'):
        raise ValueError('CONFIG_MODULES not enabled')
    original = build / 'vmlinux.o'
    if require_file(original)[:4] != b'\x7fELF':
        raise ValueError('vmlinux.o is not a real ELF object')
    modpost = build / 'scripts/mod/modpost'
    if not modpost.is_file() or not os.access(modpost, os.X_OK):
        raise ValueError('pinned compiled Kbuild modpost executable missing')
    if not out.is_dir():
        raise ValueError('output directory must exist and be explicitly owned')
    # This particular modpost recognises the kernel only when its input is
    # named precisely "vmlinux.o", NOT an absolute path to vmlinux.o.
    with tempfile.TemporaryDirectory(prefix='v851se-modpost-', dir=out) as td:
        work = Path(td)
        (work / 'vmlinux.o').symlink_to(original)
        subprocess.run([str(modpost), '-M', '-o', 'Module.symvers', 'vmlinux.o'],
                       cwd=work, check=True, timeout=90, capture_output=True)
        generated = require_file(work / 'Module.symvers')
        count = verify_symbols(generated)
        target = out / 'Module.symvers'
        if target.exists() and target.read_bytes() != generated:
            raise ValueError('different Module.symvers already exists: refusing overwrite')
        if not target.exists():
            target.write_bytes(generated)
    return {
        'result': 'OFFLINE KBUILD EXPORTS PASS (not Yocto staged; no external .ko built)',
        'kernel_release': EXPECTED_RELEASE,
        'export_count': count,
        'required_gadget_exports': sorted(REQUIRED),
        'input_vmlinux_o_sha256': hashlib.sha256(original.read_bytes()).hexdigest(),
        'module_symvers_sha256': hashlib.sha256(generated).hexdigest(),
        'output': str((out / 'Module.symvers').resolve()),
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--kernel-build-dir', type=Path, required=True)
    p.add_argument('--owned-output-dir', type=Path, required=True)
    args = p.parse_args()
    try:
        print(json.dumps(generate(args.kernel_build_dir, args.owned_output_dir), indent=2))
    except (ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as err:
        p.exit(1, f'BLOCKED: {err}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
