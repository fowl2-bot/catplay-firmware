#!/usr/bin/env python3
"""Privately validate the complete *generated* V851SE boot component set.

One build-only, text-only integration entrypoint. All binary inputs stay local.
Requires four real build Kconfigs, three eGON images, five linked ELFs, a
board DTB and a generated FIT. Never describes these as flashable or tested
on physical hardware. Unlike the FIT-only checker, this ties the default
FIT FDT to the separately built board DTB where possible.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import zlib


ROOT = Path(__file__).resolve().parent
SPL_VARIANTS = ('main', 'fel', 'staging')
UBOOT_VARIANTS = ('main', 'staging-proper')


def module(filename: str):
    spec = importlib.util.spec_from_file_location(filename.replace('-', '_'), ROOT / filename)
    assert spec and spec.loader
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def from_elf(readelf: str, elf: Path) -> tuple[str, str]:
    def read(flag: str) -> str:
        proc = subprocess.run([readelf, flag, str(elf)], check=True,
                              capture_output=True, text=True)
        return proc.stdout
    return read('-hW'), read('-lW')


def fit_board_dtb_agreement(fit_bytes: bytes, dtb_bytes: bytes,
                            libfdt: str | None, config: str) -> dict[str, object]:
    """Require default FIT FDT bytes to match the deployed board DTB.

    Other compatible FIT configurations remain separately checked by the FIT
    verifier, but need hardware selector evidence before saying they execute.
    """
    fitmod = module('check-v851se-fit.py')
    tree = fitmod.Fdt(fit_bytes, libfdt)
    confs = tree.path('/configurations')
    default_name = fitmod.textprop(tree.prop(confs, 'default'), 'default')
    selected = {tree.name(n): n for n in tree.children(confs)}
    if default_name not in selected:
        raise ValueError('unresolved default FIT configuration')
    ref = tree.prop(selected[default_name], 'fdt')
    if ref is None:
        return {'default_fit_fdt_present': False,
                'default_fit_fdt_identical_to_deploy_dtb': False,
                'default_fit_fdt_integrity_verified': False}
    fdt_name = fitmod.textprop(ref, 'FIT configuration FDT reference')
    images = tree.path('/images')
    available = {tree.name(n): n for n in tree.children(images)}
    if fdt_name not in available:
        raise ValueError('default FIT FDT refers to missing image')
    node = available[fdt_name]
    actual = fitmod.image_bytes(tree, node)
    # FIT FDT payloads can be compressed independently of the separately
    # deployed raw DTB. Hash verification above authenticates payload *bytes*
    # only to the unsigned CRC digest in the FIT; comparisons need the
    # *decompressed* FDT. Enforce the same 16 MiB output bound as FIT verifier.
    expanded_size, compressed = fitmod.loaded_payload_size(tree, node, actual, config)
    if compressed:
        actual = zlib.decompress(actual, 16 + zlib.MAX_WBITS)
        if len(actual) != expanded_size:
            raise ValueError('decompressed default FIT FDT length mismatch')
    return {'default_fit_fdt_present': True,
            'default_fit_fdt_compression': 'gzip' if compressed else 'none',
            'default_fit_fdt_expanded_bytes': len(actual),
            'default_fit_fdt_identical_to_deploy_dtb':
                hashlib.sha256(actual).digest() == hashlib.sha256(dtb_bytes).digest(),
            'default_fit_fdt_integrity_verified': True}


def bootargs_rootfs_contract(fit_bytes: bytes, dtb_bytes: bytes,
                             libfdt: str | None) -> dict[str, object]:
    """Reject a demonstrably contradictory DTB root argument and FIT layout.

    The kernel could receive overridden arguments from its loader, so an
    absent chosen/bootargs is *unknown*, not a verified bootable rootfs. The
    FIT config may also be selected by a board-specific callback at runtime.
    No guessed /dev/mtdblockX mapping, NAND partition or UBI volume is used.
    """
    fitmod = module('check-v851se-fit.py')
    fdt = fitmod.Fdt(dtb_bytes, libfdt)
    try:
        chosen = fdt.path('/chosen')
    except ValueError:
        chosen = None
    raw = fdt.prop(chosen, 'bootargs') if chosen is not None else None
    bootargs = fitmod.textprop(raw, 'FDT chosen bootargs') if raw is not None else None
    root_tokens = ([token[5:] for token in bootargs.split() if token.startswith('root=')]
                   if bootargs is not None else [])
    if len(root_tokens) > 1:
        raise ValueError('multiple root= arguments in generated DTB')
    fit = fitmod.Fdt(fit_bytes, libfdt)
    confs = fit.path('/configurations')
    default = fitmod.textprop(fit.prop(confs, 'default'), 'default FIT config')
    options = {fit.name(n): n for n in fit.children(confs)}
    if default not in options:
        raise ValueError('default FIT configuration absent')
    ramdisk_ref = fit.prop(options[default], 'ramdisk')
    has_ramdisk = ramdisk_ref is not None
    if has_ramdisk:
        fitmod.textprop(ramdisk_ref, 'default FIT ramdisk reference')
    target = root_tokens[0] if root_tokens else None
    # This is a structural contradiction, not a claim that a bare kernel
    # without these chosen args cannot boot with another valid boot policy.
    if target == '/dev/initrd' and not has_ramdisk:
        raise ValueError('DTB root=/dev/initrd but default FIT has no ramdisk')
    kind = ('initrd' if target == '/dev/initrd' else
            'other-explicit' if target else 'not-declared-in-dtb')
    return {'compiled_dtb_bootargs_present': bootargs is not None,
            'compiled_dtb_root_device_class': kind,
            'default_fit_ramdisk_declared': has_ramdisk,
            'rootfs_bootability_verified': False,
            'runtime_bootargs_override_excluded': False,
            'rootfs_storage_location_verified': False}


def validate(build_root: Path, fit_path: Path, dtb_path: Path,
             readelf: str, libfdt: str | None) -> dict[str, object]:
    # Fail closed if the private deploy result or any build variant is absent.
    fit_bytes = fit_path.read_bytes()
    dtb_bytes = dtb_path.read_bytes()
    artifactmod = module('check-v851se-artifacts.py')
    elfmod = module('check-v851se-elf.py')
    fitmod = module('check-v851se-fit.py')
    dtbmod = module('check-v851se-dtb.py')
    bootmod = module('check-v851se-boot.py')
    source_defconfig = (ROOT.parents[1] /
        'meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig').read_text()
    configs: dict[str, str] = {}
    for variant in (*SPL_VARIANTS, 'staging-proper'):
        path = build_root / f'v851-{variant}' / '.config'
        configs[variant] = path.read_text()
    bootmod.check_resolved_config(configs['main'], source_defconfig)
    spl: dict[str, dict] = {}
    proper: dict[str, dict] = {}
    for variant in SPL_VARIANTS:
        base = build_root / f'v851-{variant}'
        binary = (base / 'spl/sunxi-spl.bin').read_bytes()
        artifact = artifactmod.validate(binary, configs[variant], variant=variant)
        h, ph = from_elf(readelf, base / 'spl/u-boot-spl')
        linked = elfmod.validate(h, ph, configs[variant], variant=variant, kind='spl')
        spl[variant] = {'egon_bytes': artifact['egon_bytes'],
                        'egon_sram_headroom_bytes': artifact['egon_sram_headroom_bytes'],
                        'elf_entry': linked['entry'],
                        'linked_bss_bytes': linked['linked_bss_bytes']}
    for variant in UBOOT_VARIANTS:
        base = build_root / f'v851-{variant}'
        binary = (base / 'u-boot.bin').read_bytes()
        h, ph = from_elf(readelf, base / 'u-boot')
        linked = elfmod.validate(h, ph, configs[variant], variant=variant, kind='u-boot')
        proper[variant] = {'binary_bytes': len(binary), 'elf_entry': linked['entry'],
                           'highest_loaded_address_exclusive': linked['highest_loaded_address_exclusive']}
    fdt_result = dtbmod.verify_dtb(dtb_bytes, libfdt)
    fit_result = fitmod.verify_fit(fit_bytes, configs['main'], libfdt)
    relation = fit_board_dtb_agreement(fit_bytes, dtb_bytes, libfdt,
                                       configs['main'])
    if not relation['default_fit_fdt_present']:
        raise ValueError('generated FIT default configuration lacks a board FDT')
    if not relation['default_fit_fdt_identical_to_deploy_dtb']:
        raise ValueError('generated FIT default FDT differs from the built board DTB')
    rootfs = bootargs_rootfs_contract(fit_bytes, dtb_bytes, libfdt)
    return {
        'generated_component_contract': 'PASS (offline artifacts; not hardware tested)',
        'resolved_main_kconfig_verified': True,
        'spl_variants': spl, 'u_boot_proper_variants': proper,
        'compiled_board_dtb': {
            'bytes': fdt_result['dtb_bytes'],
            'declared_dram_bytes': fdt_result['declared_dram_bytes'],
            'actual_cma_placement_verified': False},
        'rootfs_bootargs': rootfs,
        'fit': {'bytes': fit_result['fit_bytes'], 'image_count': fit_result['image_count'],
                'hash_count': fit_result['hash_count'], 'algorithms': fit_result['algorithms'],
                'memory': fit_result['memory'], 'configuration': fit_result['configuration'],
                **relation},
        'fit_input_generation_provenance_attested': False,
        'image_runtime_load_addresses_verified': False,
        'nand_id_ecc_geometry_verified': False,
        'independent_rom_fel_recovery_verified': False,
        'signed_or_authenticated_fit': False,
        'hardware_boot_verified': False,
        'flashable': False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-root', type=Path, required=True,
                        help='trusted private build directory containing v851-{main,fel,staging,staging-proper}')
    parser.add_argument('--fit', type=Path, required=True, help='generated private fitImage, not uploaded')
    parser.add_argument('--dtb', type=Path, required=True, help='compiled board DTB')
    parser.add_argument('--readelf', required=True, help='GNU ARM readelf executable')
    parser.add_argument('--libfdt', help='actual native libfdt.so.1 path')
    args = parser.parse_args()
    try:
        result = validate(args.build_root, args.fit, args.dtb, args.readelf, args.libfdt)
    except (ValueError, AssertionError, OSError, subprocess.CalledProcessError) as exc:
        # A deliberately small failure record: never print private bytes or
        # paths and never substitute a synthetic fixture for a missing file.
        reason = ('input missing or unreadable' if isinstance(exc, OSError)
                  else 'GNU readelf could not inspect supplied linked ELF'
                  if isinstance(exc, subprocess.CalledProcessError) else str(exc))
        print(json.dumps({'generated_component_contract': 'FAIL',
                          'reason': reason, 'flashable': False}), file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
