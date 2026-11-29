#!/usr/bin/env python3
"""Fail-closed preflight for real V851SE external CatPlay kernel module builds.

The successful `linux-sunxi:do_compile` makes Image/vmlinux, but it does not
produce kernel Module.symvers or populate STAGING_KERNEL_BUILDDIR. Yocto's
kernel.bbclass do_shared_workdir / do_compile_kernelmodules supply both.
This gate checks real artifacts only; it never manufactures module symbols.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

EXPECTED_RELEASE = '7.2.13-c2a'
# Real EXPORT_SYMBOL_GPL names present in the pinned CatPlay 7.2.13 tree.
# Direct external module imports verified against the pinned 7.2.13-c2a
# Kbuild exports. In the actual kernel usb_gadget_register_driver() is a
# header macro forwarding to usb_gadget_register_driver_owner(), so check
# the real link name rather than wrongly requiring a macro in Module.symvers.
REQUIRED_EXPORTS = frozenset({
    'class_create', 'sysfs_emit', 'sysfs_create_link',
    'usb_ep_alloc_request', 'usb_ep_autoconfig', 'usb_ep_disable',
    'usb_ep_free_request', 'usb_ep_queue',
    'usb_gadget_register_driver_owner', 'usb_gadget_unregister_driver',
    'usb_get_dev', 'usb_put_dev', 'usb_submit_urb', 'usb_kill_urb',
    'usb_role_switch_get', 'usb_role_switch_set_role',
})
REQUIRED_CONFIG = frozenset({
    'CONFIG_MODULES=y', 'CONFIG_USB_GADGET=y',
    'CONFIG_USB_ROLE_SWITCH=y', 'CONFIG_USB_MUSB_SUNXI=y',
})


class PreflightError(ValueError):
    pass


def required_file(path: Path) -> bytes:
    if not path.is_file() or path.stat().st_size == 0:
        raise PreflightError(f'missing or empty real build artifact: {path}')
    return path.read_bytes()


def validate(build: Path, staging: Path, release: str = EXPECTED_RELEASE) -> dict:
    # The independent, read-only-input preflight stage is deliberately not
    # produced by Yocto. Never accept it as authoritative kernel staging.
    if (staging / 'OFFLINE_STAGE_NOT_OFFICIAL.json').exists():
        raise PreflightError('offline replica is not official Yocto staged kernel artifacts')
    config = required_file(build / '.config')
    text = config.decode('utf-8')
    if f'CONFIG_LOCALVERSION="-{release.split("-", 1)[1]}"\n' not in text:
        raise PreflightError('resolved kernel config lacks expected C2A localversion')
    missing_config = sorted(REQUIRED_CONFIG - set(text.splitlines()))
    if missing_config:
        raise PreflightError(f'resolved kernel config lacks required gadget/role flags: {missing_config}')
    if required_file(build / 'include/config/kernel.release').decode().strip() != release:
        raise PreflightError('real kernel.release does not match required gadget-module ABI')
    if required_file(build / 'include/generated/utsrelease.h').decode().strip() != f'#define UTS_RELEASE "{release}"':
        raise PreflightError('real UTS_RELEASE does not match required gadget-module ABI')
    required_file(build / 'include/generated/autoconf.h')

    staged_release = required_file(staging / 'include/config/kernel.release').decode().strip()
    if staged_release != release or required_file(staging / 'kernel-abiversion').decode().strip() != release:
        raise PreflightError('Yocto staged kernel ABI release mismatch; do_shared_workdir not ready')
    if required_file(staging / '.config') != config:
        raise PreflightError('Yocto staged kernel config differs from compiled kernel config')
    required_file(staging / 'include/generated/autoconf.h')
    required_file(staging / 'scripts/module.lds')
    original_symvers = required_file(build / 'Module.symvers')
    staged_symvers = required_file(staging / 'Module.symvers')
    if original_symvers != staged_symvers:
        raise PreflightError('staged Module.symvers differs from actual kernel exports')
    names = set()
    for line in original_symvers.decode('utf-8').splitlines():
        fields = line.split('\t')
        if len(fields) < 4 or not re.fullmatch(r'0x[0-9a-fA-F]+', fields[0]):
            raise PreflightError('malformed real Module.symvers line')
        names.add(fields[1])
    missing = sorted(REQUIRED_EXPORTS - names)
    if missing:
        raise PreflightError(f'kernel Module.symvers missing CatPlay gadget exports: {missing}')
    return {
        'kernel_release': release,
        'real_exported_symbol_count': len(names),
        'required_gadget_exports': sorted(REQUIRED_EXPORTS),
        'module_symvers_sha256': hashlib.sha256(original_symvers).hexdigest(),
        'staged_config_sha256': hashlib.sha256(config).hexdigest(),
        'result': 'PASS: real Kbuild exports and Yocto staged kernel headers ready; external CatPlay gadget .ko not verified',
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel-build-dir', type=Path, required=True)
    parser.add_argument('--staging-kernel-builddir', type=Path, required=True)
    parser.add_argument('--kernel-release', default=EXPECTED_RELEASE)
    args = parser.parse_args()
    try:
        result = validate(args.kernel_build_dir, args.staging_kernel_builddir, args.kernel_release)
    except (PreflightError, UnicodeError) as exc:
        print(f'BLOCKED: {exc}', file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
