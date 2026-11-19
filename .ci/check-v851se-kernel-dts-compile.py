#!/usr/bin/env python3
"""Reproducible standalone public V851SE DTS compile (not a Yocto kernel build).

Use GNU cpp + dtc with headers from *exact* pinned Linux commit and the
checked-in V853 CCU binding patch. All network downloads are allowlisted and
SHA-256 checked. Use --header-cache for offline reproduction; no stock FDT or
hardware access. On the minimal DawnHA container, pass --cpp and --dtc paths.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
REVISION = '3c172eede0d6b889ead876f45cc843070209208f'
SRC = ROOT / 'meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts'
DTSI_DIR = ROOT / 'meta-sunxi/recipes-kernel/linux-sunxi/files/arch/arm/boot/dts/allwinner'
CLOCK_PATCH = ROOT / 'meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/clk/sunxi-ng/0006-clk-sunxi-ng-add-V853-V851S-CCU-support.patch'
PUBLIC_HEADERS = {
    'clock/sun6i-rtc.h': 'd024c0202f9b6e4d8e343be726bce0785dcaba659ed7235f4c866f9dd325e8c0',
    'interrupt-controller/arm-gic.h': '80dc56e8aa61b3681ee42fb0bfd34bf35ea2578ac6d82f1fa972b963667e8ff7',
    'interrupt-controller/irq.h': '392400a309a54ea5b1a2ac2e52773d3ab68e07323109b9aed88a69fedc74e082',
    'power/allwinner,sun8i-v853-ppu.h': '3967699d8b46761372f2a7d0dda160dbe3bf6643ea249ffdc385adb46cc600be',
    'gpio/gpio.h': '5423b3866877ead0920ec978b5b072f06087443033a72445b39faed8f288ddc1',
}
PATCH_BINDINGS = {
    'clock/allwinner,sun8i-v853-ccu.h',
    'clock/allwinner,sun8i-v853-r-ccu.h',
    'reset/allwinner,sun8i-v853-ccu.h',
    'reset/allwinner,sun8i-v853-r-ccu.h',
}


def require(condition: bool, detail: str) -> None:
    if not condition:
        raise AssertionError(detail)


def sha256(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def stage_public_headers(include_dir: Path, offline_cache: Path | None) -> None:
    for name, expected_hash in PUBLIC_HEADERS.items():
        if offline_cache is None:
            url = f'https://raw.githubusercontent.com/gregkh/linux/{REVISION}/include/dt-bindings/{name}'
            with urlopen(url, timeout=30) as response:
                content = response.read()
        else:
            content = (offline_cache / 'dt-bindings' / name).read_bytes()
        require(sha256(content) == expected_hash,
                f'Pinned Linux binding changed: {name} (expected SHA-256 {expected_hash})')
        destination = include_dir / 'dt-bindings' / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)


def stage_patch_headers(include_dir: Path) -> None:
    # The V853 clock/reset definitions are new files introduced by this kernel
    # patch; extracting only '+' lines faithfully reconstructs those files.
    headers: dict[str, list[str]] = {}
    current = None
    for line in CLOCK_PATCH.read_text().splitlines():
        if line.startswith('diff '):
            current = None
            match = re.search(r' b/include/dt-bindings/([^ ]+)$', line)
            if match and match.group(1) in PATCH_BINDINGS:
                current = match.group(1)
                require(current not in headers, f'Duplicate V853 binding file {current}')
                headers[current] = []
        elif current is not None and line.startswith('+') and not line.startswith('+++'):
            headers[current].append(line[1:])
    require(set(headers) == PATCH_BINDINGS, 'V853 patched kernel binding set changed')
    for name, lines in headers.items():
        require(lines and lines[0].startswith('/*'), f'Unexpected V853 binding content {name}')
        destination = include_dir / 'dt-bindings' / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text('\n'.join(lines) + '\n')


def compile_dtb(src: Path, include_dir: Path, output: Path, cpp: str, dtc: str,
                yocto_dtc: bool = False, bootargs: str | None = None) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    preprocessor = [cpp, '-nostdinc', '-I', str(include_dir), '-I', str(DTSI_DIR),
                    '-undef', '-D__DTS__', '-x', 'assembler-with-cpp', str(src)]
    if bootargs is not None:
        # C2A_DTC_STRINGS injects this macro in the real devicetree recipe.
        # Reproduce it without a shell, but reject multiline/non-printable
        # values that might change CPP semantics unexpectedly.
        require(len(bootargs) <= 4096 and all(32 <= ord(c) <= 126 for c in bootargs),
                'Invalid C2A_BOOTARGS: expected printable ASCII <=4096 bytes')
        preprocessor.insert(-1, '-DC2A_BOOTARGS=' + json.dumps(bootargs))
    result = subprocess.run(preprocessor, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    require(not result.stderr, f'CPP diagnostics:\n{result.stderr.decode(errors="replace")}')
    # Match the observed v851s3-dtb_git's BitBake invocation if requested:
    # reserve eight FDT memreserve slots, 12 KiB padding, emit __symbols__.
    # This still uses a host compiler and only public headers, not BitBake.
    dtc_options = ['-R', '8', '-b', '0', '-p', '0x3000', '-@'] if yocto_dtc else []
    completed = subprocess.run([dtc, *dtc_options, '-I', 'dts', '-O', 'dtb', '-o', str(output)],
                               input=result.stdout, capture_output=True, check=True)
    require(not completed.stderr, f'DTC warnings/errors:\n{completed.stderr.decode(errors="replace")}')


def check(src: Path, output: Path, cpp: str, dtc: str, offline_cache: Path | None,
          yocto_dtc: bool = False, bootargs: str | None = None) -> str:
    require(src.is_file(), f'Missing public DTS source: {src}')
    with tempfile.TemporaryDirectory(prefix='v851se-dts-bindings-') as temp:
        include_dir = Path(temp) / 'include'
        stage_public_headers(include_dir, offline_cache)
        stage_patch_headers(include_dir)
        compile_dtb(src, include_dir, output, cpp, dtc, yocto_dtc, bootargs)
    parser = runpy.run_path(str(Path(__file__).with_name('check-v851se-kernel-dtb.py')))
    parser['check'](output)
    digest = sha256(output.read_bytes())
    print(f'V851SE standalone DTS: PASS {output.stat().st_size} bytes SHA-256 {digest}; '
          f'Linux bindings {REVISION} (no real Linux/Yocto build)')
    return digest


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source', type=Path, default=SRC)
    cli.add_argument('--output', type=Path, help='optional path to preserve generated public DTB')
    cli.add_argument('--cpp', default='cpp')
    cli.add_argument('--dtc', default='dtc')
    cli.add_argument('--yocto-dtc-flags', action='store_true',
                     help='match v851s3-dtb recipe flags -R 8 -b 0 -p 0x3000 -@')
    cli.add_argument('--bootargs', help='optional build-generated C2A_BOOTARGS macro (not a stock-device guess)')
    cli.add_argument('--header-cache', type=Path,
                     help='offline public headers cached under dt-bindings/; SHA-256 checked')
    args = cli.parse_args()
    if args.output:
        check(args.source, args.output, args.cpp, args.dtc, args.header_cache, args.yocto_dtc_flags, args.bootargs)
    else:
        with tempfile.TemporaryDirectory(prefix='v851se-dts-out-') as temp:
            check(args.source, Path(temp) / 'v851se-yunlian.dtb', args.cpp,
                  args.dtc, args.header_cache, args.yocto_dtc_flags, args.bootargs)
