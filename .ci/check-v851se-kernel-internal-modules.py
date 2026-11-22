#!/usr/bin/env python3
"""Check actual isolated ARM Kbuild modules against the verified C2A kernel.

An isolated 'make modules' is real Kbuild output, NOT a Yocto
'do_compile_kernelmodules' task and not proof of CatPlay external gadget ABI.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

KERNEL_RELEASE = '7.2.13-c2a'
BASELINE_SHAS = {
    '.config': '10f39d0d1d1c16775042d23fab2960338ec3b7599bd9493498532d96c12baa10',
    'arch/arm/boot/Image': '03c4c638a12b8cc629a5fdb6fb933e957816facd67fbc6f451437af6a2f99668',
    'vmlinux.o': '4707458c9a7fe16d0979163c7b63fd76bbb6f75b6191ad8ec5e329526db2cb7e',
}
MODULES = {
    'drivers/bluetooth/btrtl.ko': 'drivers/bluetooth/btrtl',
    'drivers/bluetooth/hci_uart.ko': 'drivers/bluetooth/hci_uart',
    'lib/crc/crc-ccitt.ko': 'lib/crc/crc-ccitt',
}
REQUIRED_EXTRA_EXPORTS = {
    'drivers/bluetooth/btrtl': frozenset({
        'btrtl_set_driver_name','btrtl_free','btrtl_initialize',
        'btrtl_download_firmware','btrtl_set_quirks','btrtl_setup_realtek',
        'btrtl_shutdown_realtek','btrtl_get_uart_settings',
    }),
    'drivers/bluetooth/hci_uart': frozenset({
        'hci_uart_tx_wakeup','hci_uart_register_device_priv',
        'hci_uart_unregister_device','h4_recv_buf',
    }),
    'lib/crc/crc-ccitt': frozenset({'crc_ccitt','crc_ccitt_table'}),
}

class EvidenceError(ValueError):
    pass


def required(path: Path) -> bytes:
    if not path.is_file() or path.stat().st_size == 0:
        raise EvidenceError(f'missing or empty real build artifact: {path}')
    return path.read_bytes()


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def validate_arm_module(blob: bytes, release: str = KERNEL_RELEASE) -> str:
    if len(blob) < 52 or blob[:6] != b'\x7fELF\x01\x01':
        raise EvidenceError('module is not a little-endian ELF32 object')
    e_type,e_machine = struct.unpack_from('<HH', blob, 16)
    if (e_type,e_machine) != (1,40):
        raise EvidenceError(f'module is not ARM ET_REL (got type={e_type}, arch={e_machine})')
    found = [s[len(b'vermagic='):] for s in blob.split(b'\x00') if s.startswith(b'vermagic=')]
    if len(found) != 1:
        raise EvidenceError('expected exactly one ELF module vermagic')
    try:vermagic = found[0].decode('ascii')
    except UnicodeError as e:raise EvidenceError('non-ASCII module vermagic') from e
    if not vermagic.startswith(release + ' '):
        raise EvidenceError(f'module vermagic/release mismatch: {vermagic!r}')
    if 'ARMv7' not in vermagic:
        raise EvidenceError(f'module vermagic architecture mismatch: {vermagic!r}')
    return vermagic


def parse_symvers(blob: bytes) -> dict[str, tuple[str,str,str]]:
    items={}
    try:lines=blob.decode('utf-8').splitlines()
    except UnicodeError as e:raise EvidenceError('non-UTF8 symvers') from e
    for line in lines:
        cols=line.split('\t')
        if len(cols)<4 or len(cols[0])!=10 or not cols[0].startswith('0x'):
            raise EvidenceError('malformed Module.symvers record')
        name=cols[1]
        if not name or name in items:
            raise EvidenceError(f'duplicate/empty Module.symvers symbol: {name}')
        items[name]=(cols[0],cols[2],cols[3])
    return items


def validate_symbols(builtin: bytes, complete: bytes) -> tuple[int,int]:
    old,new = parse_symvers(builtin),parse_symvers(complete)
    if len(old)<1000:
        raise EvidenceError('baseline built-in export table is suspiciously small')
    if not old.items() <= new.items():
        raise EvidenceError('completed Kbuild symbols missing or changed built-in exports')
    extra = {k:v for k,v in new.items() if k not in old}
    expected_count=sum(map(len,REQUIRED_EXTRA_EXPORTS.values()))
    if len(extra) != expected_count:
        raise EvidenceError(f'expected {expected_count} new in-tree module exports, got {len(extra)}')
    for module,required_names in REQUIRED_EXTRA_EXPORTS.items():
        observed = {name for name,rec in extra.items() if rec[1]==module}
        if observed != required_names:
            raise EvidenceError(f'in-tree exports mismatch {module}: missing {sorted(required_names-observed)}, extra {sorted(observed-required_names)}')
    return len(old),len(new)


def verify(baseline: Path, copy: Path, builtin_symvers: Path, expected_shas: dict[str,str] = BASELINE_SHAS) -> dict:
    for rel,sha in expected_shas.items():
        real,isolated=required(baseline/rel),required(copy/rel)
        if digest(real)!=sha or real!=isolated:
            raise EvidenceError(f'isolated input {rel} differs from verified baseline')
    for name in ('include/config/kernel.release','include/generated/utsrelease.h'):
        orig, current=required(baseline/name),required(copy/name)
        if orig!=current:
            raise EvidenceError(f'kernel release header differs from original: {name}')
    if required(copy/'include/config/kernel.release').decode().strip()!=KERNEL_RELEASE:
        raise EvidenceError('kernel.release not 7.2.13-c2a')
    if b'SECTIONS {' not in required(copy/'scripts/module.lds'):
        raise EvidenceError('no real Kbuild-generated module linker script')
    if b'CONFIG_MODULES=y\n' not in required(copy/'.config'):
        raise EvidenceError('MODULES disabled in Kbuild config')
    results={}
    for rel in MODULES:
        blob=required(copy/rel)
        results[rel]={'bytes':len(blob),'sha256':digest(blob),'vermagic':validate_arm_module(blob)}
    original_exports=required(builtin_symvers)
    complete_exports=required(copy/'Module.symvers')
    builtin_count,complete_count=validate_symbols(original_exports,complete_exports)
    return {
        'result':'OFFLINE_REAL_KBUILD_ARM_MODULES_PASS_NOT_OFFICIAL_YOCTO_STAGING',
        'kernel_release':KERNEL_RELEASE,
        'baseline_input_checksums':expected_shas,
        'built_in_symbol_count':builtin_count,
        'complete_symbol_count':complete_count,
        'added_in_tree_module_exports':complete_count-builtin_count,
        'module_symvers_sha256':digest(complete_exports),
        'module_linker_script_sha256':digest(required(copy/'scripts/module.lds')),
        'actual_arm_elf_modules':results,
        'still_unverified':['authoritative Yocto shared_workdir/compile_kernelmodules task',
                            'five external CatPlay USB gadget .ko and vermagic',
                            'actual module load/boot and hardware'],
    }


def main() -> int:
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline-kernel-build-dir',required=True,type=Path)
    p.add_argument('--isolated-kbuild-dir',required=True,type=Path)
    p.add_argument('--baseline-builtin-symvers',required=True,type=Path)
    a=p.parse_args()
    try:res=verify(a.baseline_kernel_build_dir,a.isolated_kbuild_dir,a.baseline_builtin_symvers)
    except (EvidenceError,UnicodeError) as e:
        print(f'BLOCKED: {e}',file=sys.stderr);return 1
    print(json.dumps(res,indent=2,sort_keys=True));return 0

if __name__=='__main__':raise SystemExit(main())
