#!/usr/bin/env python3
"""Walk real OE runtime pkgdata and package aliases, including version constraints.

Requires the pinned BitBake Python library on PYTHONPATH; this verifies actual
metadata and .packaged markers, not rootfs contents, package archive signatures,
or ELF loadability. No package installation or build changes.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from collections import deque
from typing import Callable

from check_runtime_pkgdata import FIRMWARE_PKG, MODULE_NAMES, HCI_MODULE_NAMES, NVRAM_PKG, PkgdataError, pkgdata_lines
from radio_kernel_release import read_release

SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9+._()%-]*")


def safe_name(name: str) -> str:
    if not SAFE_NAME.fullmatch(name) or name.endswith('.packaged'):
        raise PkgdataError(f"unsafe package/provider name: {name!r}")
    return name


def regular(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def package_version(meta: dict[str, str]) -> str:
    if not meta.get('PKGV'):
        raise PkgdataError('missing PKGV in generated package metadata')
    epoch = meta.get('PKGE', '')
    return (epoch + ':' if epoch and epoch != '0' else '') + meta['PKGV'] + ('-' + meta['PKGR'] if meta.get('PKGR') else '')


def resolve(runtime: Path, name: str, parse: Callable) -> tuple[Path, dict[str, str], list[str | None]]:
    safe_name(name)
    direct = runtime / name
    if direct.is_symlink():
        raise PkgdataError(f"symlink in canonical runtime directory: {name}")
    if regular(direct):
        meta = pkgdata_lines(direct)
        return direct, meta, [package_version(meta)]
    reverse = runtime.parent / 'runtime-reverse' / name
    if reverse.is_symlink():
        target = reverse.readlink()
        if target != Path('..') / 'runtime' / safe_name(target.name):
            raise PkgdataError(f"unsafe reverse alias: {name}")
        path = runtime / target.name
        if not regular(path):
            raise PkgdataError(f"dangling or chained reverse alias: {name}")
        meta = pkgdata_lines(path)
        if meta.get('PKG') != name:
            raise PkgdataError(f"reverse alias PKG mismatch: {name}")
        return path, meta, [package_version(meta)]
    if reverse.exists():
        raise PkgdataError(f"unexpected reverse alias file: {name}")
    providers = runtime.parent / 'runtime-rprovides' / name
    if providers.is_symlink():
        raise PkgdataError(f"symlinked provider directory: {name}")
    candidates = []
    if providers.is_dir():
        for alias in sorted(providers.iterdir()):
            internal = safe_name(alias.name)
            path = runtime / internal
            if not alias.is_symlink() or alias.readlink() != Path('../..') / 'runtime' / internal or not regular(path):
                raise PkgdataError(f"invalid provider link for {name}: {internal}")
            # OE indexes all split packages, including empty/unemitted ones.
            if not regular(runtime / (internal + '.packaged')):
                continue
            meta = pkgdata_lines(path)
            provides = parse(meta.get('RPROVIDES', ''))
            if name not in provides:
                raise PkgdataError(f"provider metadata does not declare {name}: {internal}")
            versions = []
            for constraint in provides[name]:
                op, version = constraint.split(None, 1)
                if op not in ('=', '=='):
                    raise PkgdataError(f"unsupported versioned provide: {name} ({constraint})")
                versions.append(version)
            candidates.append((path, meta, versions or [None]))
    if len(candidates) != 1:
        raise PkgdataError(f"{'ambiguous' if candidates else 'missing'} runtime provider: {name}")
    return candidates[0]


def walk(runtime: Path, roots: list[str], parse: Callable, compare: Callable) -> dict:
    if not runtime.is_dir() or runtime.is_symlink():
        raise PkgdataError('expected real runtime pkgdata directory')
    queue = deque(('<root>', name, []) for name in roots)
    visited: dict[str, dict] = {}
    edges = []
    while queue:
        owner, name, constraints = queue.popleft()
        try:
            path, meta, versions = resolve(runtime, name, parse)
            if not regular(runtime / (path.name + '.packaged')):
                raise PkgdataError(f"missing .packaged marker for {path.name}")
            if not meta.get('PKG'):
                raise PkgdataError(f"missing PKG for {path.name}")
            for constraint in constraints:
                op, version = constraint.split(None, 1)
                if not any(v is not None and compare(v, version, op) for v in versions):
                    raise PkgdataError(f"unsatisfied version {name} ({constraint}), provider versions={versions}")
        except (ValueError, OSError) as exc:
            raise PkgdataError(f"{owner} -> {name}: {exc}") from exc
        edges.append({'from': owner, 'dependency': name, 'constraints': constraints, 'resolved': path.name})
        if path.name in visited:
            continue
        visited[path.name] = {'package': meta['PKG'], 'version': package_version(meta)}
        for dependency, versions in parse(meta.get('RDEPENDS', '')).items():
            queue.append((path.name, dependency, versions))
    return {'inspection': 'generated runtime pkgdata and .packaged markers; not an installed rootfs',
            'roots': roots, 'packages': visited, 'edges': edges, 'unresolved': 0}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runtime', type=Path, required=True)
    p.add_argument('--kernel-release-file', type=Path, required=True)
    p.add_argument('--report', type=Path, required=True)
    args = p.parse_args()
    try:
        from bb.utils import explode_dep_versions2, vercmp_string_op
        release = read_release(args.kernel_release_file)
        roots = ['aic8800', FIRMWARE_PKG, NVRAM_PKG, 'hostapd', 'wireless-regdb-static', 'bluez5', 'dbus-1', 'libdbus-1-3', 'dropbear', 'busybox', f'kernel-{release}']
        roots.extend(f'kernel-module-{name}-{release}' for name in (*MODULE_NAMES, *HCI_MODULE_NAMES))
        report = walk(args.runtime, roots, explode_dep_versions2, vercmp_string_op)
        report['kernel_release'] = release
        args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
    except (ImportError, ValueError, OSError) as exc:
        print(f'Radio pkgdata closure FAILED: {exc}', file=sys.stderr)
        return 1
    print(f"Verified {len(report['packages'])} packaged metadata entries and {len(report['edges'])} resolved dependency edges")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
