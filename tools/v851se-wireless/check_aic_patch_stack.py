#!/usr/bin/env python3
"""Reproduce the AIC BitBake patch order against exact pinned public source.

Host-only integration test: git archive, do_patch_aic's DOS->Unix conversion,
all Debian series patches, then SRC_URI patch files relative to recipe S.
No target compiler, source modifications, firmware publication or host install.
Only patch names, counts and non-opaque Makefile hashes enter JSON.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[2]
RECIPE = REPO / 'meta-carlinkit-mini/recipes-bsp/aic8800/aic8800_git.bb'
PRODUCT_PATCHES = REPO / 'meta-carlinkit-mini/recipes-bsp/aic8800/files'
VERSION_PATTERN = re.compile(r'^SRCREV\s*=\s*"([0-9a-f]{40})"', re.M)
FILE_PATCH = re.compile(r'file://([A-Za-z0-9_+.-]+\.patch)')


class StackError(ValueError):
    pass


def product_patch_names(recipe: str) -> list[str]:
    match = re.search(r'^SRC_URI\s*=\s*"(.*?)"', recipe, re.M | re.S)
    if not match:
        raise StackError('AIC SRC_URI is missing')
    result = FILE_PATCH.findall(match.group(1))
    if not result or len(result) != len(set(result)):
        raise StackError('AIC SRC_URI patches absent or duplicated')
    return result


def pinned_rev(recipe: str) -> str:
    match = VERSION_PATTERN.search(recipe)
    if not match:
        raise StackError('AIC revision is not an exact pinned 40-hex SHA')
    return match.group(1)


def normalize_crlf(root: Path) -> int:
    """Mirror dos2unix text conversion; never rewrite binary firmware files."""
    altered = 0
    for path in root.rglob('*'):
        if not path.is_file() or path.is_symlink():
            continue
        contents = path.read_bytes()
        if b'\x00' in contents or b'\r\n' not in contents:
            continue
        new = contents.replace(b'\r\n', b'\n')
        path.write_bytes(new)
        altered += 1
    return altered


def run_patch(patch_bin: Path, patch: Path, cwd: Path) -> dict:
    result = subprocess.run(
        [str(patch_bin), '--batch', '-p1', '-i', str(patch)],
        cwd=cwd, capture_output=True, text=True,
    )
    # GNU patch may emit a non-zero result when a reject file was produced,
    # but also explicitly reject known skip/reversal diagnostics.
    output = result.stdout + '\n' + result.stderr
    if result.returncode or re.search(r'(?i)\b(failed|skipping patch|reversed|saving rejects)\b', output):
        raise StackError(f'patch rejected: {patch.name} (exit {result.returncode})')
    offsets = len(re.findall(r'\boffset\s+[-+]?\d+\s+lines?\b', output))
    fuzz = len(re.findall(r'\bwith fuzz\b', output))
    # The baseline 38-patch series applies with no fuzz. A new fuzzy
    # application could silently hit an unrelated similar vendor function.
    if fuzz:
        raise StackError(f'patch used ambiguous fuzzy context: {patch.name} ({fuzz} hunk(s))')
    return {'name': patch.name, 'offset_hunks': offsets, 'fuzzy_hunks': 0}


def validate_bsp_symbol_contract(build_src: Path) -> None:
    """Validate BSP provider/consumer sources after full patch replay.

    Static evidence only: does not substitute for Kbuild Module.symvers,
    MODVERSIONS CRC or successful module loading.
    """
    bsp = build_src / 'aic8800_bsp'
    fdrv = build_src / 'aic8800_fdrv'
    bsp_make = (bsp / 'Makefile').read_text()
    bsp_source = (bsp / 'aicsdio.c').read_text()
    fdrv_main = (fdrv / 'rwnx_main.c').read_text()
    fdrv_sdio = (fdrv / 'aicwf_sdio.c').read_text()
    if re.search(r'(?m)^\s*aicsdio\.o\s*\\', bsp_make) is None:
        raise StackError('BSP does not include aicsdio.o in its Kbuild object list')
    for export in ('EXPORT_SYMBOL(get_sdio_func);',
                   'EXPORT_SYMBOL_GPL(aicbsp_set_subsys);'):
        if bsp_source.count(export) != 1:
            raise StackError('missing or duplicate required BSP symbol export declaration')
    if 'aicbsp_set_subsys(AIC_WIFI, AIC_PWR_ON)' not in fdrv_main:
        raise StackError('FDRV source lost BSP radio power provider call')
    if 'aicwf_sdio_probe_(get_sdio_func(), NULL)' not in fdrv_sdio:
        raise StackError('FDRV source lost BSP SDIO provider call')


def inspect(source: Path, patch_bin: Path) -> dict:
    recipe_text = RECIPE.read_text()
    rev = pinned_rev(recipe_text)
    source = source.resolve()
    if not (source / 'debian/patches/series').is_file():
        raise StackError('AIC source lacks vendor debian/patches/series')
    head = subprocess.run(['git', '-C', str(source), 'rev-parse', 'HEAD'],
                          capture_output=True, text=True, check=True).stdout.strip()
    if head != rev:
        raise StackError(f'vendor source revision does not match recipe pin: {head[:12]}')
    vendor_dir = source / 'debian/patches'
    vendor_names = [name.strip() for name in (vendor_dir / 'series').read_text().splitlines()
                    if name.strip() and not name.lstrip().startswith('#')]
    if len(vendor_names) != len(set(vendor_names)) or not vendor_names:
        raise StackError('vendor patch series absent or duplicated')
    names = product_patch_names(recipe_text)
    with tempfile.TemporaryDirectory(prefix='v851se-aic-patch-') as tmp:
        scratch = Path(tmp)
        archive = subprocess.Popen(['git', '-C', str(source), 'archive', '--format=tar', 'HEAD'],
                                   stdout=subprocess.PIPE)
        try:
            extracted = subprocess.run(['tar', '-xf', '-', '-C', str(scratch)],
                                       stdin=archive.stdout, capture_output=True, text=True)
        finally:
            if archive.stdout:
                archive.stdout.close()
        if archive.wait() or extracted.returncode:
            raise StackError('failed to extract exact vendor Git archive')
        normalized = normalize_crlf(scratch)
        vendor_results = []
        for name in vendor_names:
            path = (vendor_dir / name).resolve()
            if not path.is_file() or not path.is_relative_to(vendor_dir.resolve()):
                raise StackError('vendor patch outside pinned Debian series')
            vendor_results.append(run_patch(patch_bin, path, scratch))
        build_src = scratch / 'src/SDIO/driver_fw/driver/aic8800'
        product_results = []
        for name in names:
            path = (PRODUCT_PATCHES / name).resolve()
            if not path.is_file() or not path.is_relative_to(PRODUCT_PATCHES.resolve()):
                raise StackError('product patch missing or outside recipe layer')
            product_results.append(run_patch(patch_bin, path, build_src))
        # These invariants MUST apply to the fully patched output, not only
        # the underlying pristine vendor Makefile that unit tests can inspect.
        root_make = (build_src / 'Makefile').read_text()
        bsp_make = (build_src / 'aic8800_bsp/Makefile').read_text()
        fdrv_make = (build_src / 'aic8800_fdrv/Makefile').read_text()
        for must_have in ('export CONFIG_PREALLOC_RX_SKB = n', 'export CONFIG_PREALLOC_TXQ = n'):
            if must_have not in root_make:
                raise StackError('product low-RAM option absent from final root Makefile')
        if 'CONFIG_PREALLOC_TXQ ?= n' not in bsp_make:
            raise StackError('BSP re-enables preallocated TXQ after patch replay')
        if 'CONFIG_PREALLOC_TXQ ?= y' not in fdrv_make:
            raise StackError('FDRV original overrideable prealloc option was changed')
        validate_bsp_symbol_contract(build_src)
        return {
            'vendor_src_rev': rev,
            'inspection': 'offline GNU patch replay, not BitBake nor ARM target compilation',
            'normalized_crlf_text_files': normalized,
            'vendor_count': len(vendor_results),
            'product_count': len(product_results),
            'vendor_patches': vendor_results,
            'product_patches': product_results,
            'fuzzy_hunks': sum(x['fuzzy_hunks'] for x in vendor_results + product_results),
            'offset_hunks': sum(x['offset_hunks'] for x in vendor_results + product_results),
            'effective_makefile_sha256': {
                'top_level': hashlib.sha256(root_make.encode()).hexdigest(),
                'bsp': hashlib.sha256(bsp_make.encode()).hexdigest(),
                'fdrv': hashlib.sha256(fdrv_make.encode()).hexdigest(),
            },
            'bsp_symbol_source_contract_checked': True,
            'loadable_module_compiled': False,
            'not_hardware_tested': True,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--patch-bin', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    try:
        result = inspect(args.source, args.patch_bin)
    except (StackError, OSError, subprocess.CalledProcessError) as exc:
        print(f'V851SE AIC patch stack FAILED: {exc}', file=sys.stderr)
        return 1
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(f"AIC patch replay PASS: {result['vendor_count']} vendor + "
          f"{result['product_count']} product; {result['fuzzy_hunks']} fuzzy hunks, "
          f"{result['offset_hunks']} offset hunks; no ARM compile")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
