#!/usr/bin/env python3
"""Summarise Rust target-codegen failures without publishing source/build blobs."""
from __future__ import annotations
import argparse
from pathlib import Path
import re

ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
RELEVANT = re.compile(r'rustc-LLVM ERROR:|target does not support Thumb mode|^\s*\.thumb\s*$|^\s*--target\s|^\s*RUST_TARGET_SYS=|^\s*RUSTFLAGS=|^\s*RUST_TARGET_FEATURES=|^\s*TARGET_CFLAGS=|^\s*TARGET_ARCH=|^\s*TARGET_FPU=|^\s*TARGET_CC_ARCH=|^\s*rustc --crate-name (core|compiler_builtins)\b')

def extract(log: str) -> list[str]:
    result = []
    seen = set()
    for raw in ANSI.sub('', log).splitlines():
        # The GitHub step log prefixes tool output with timestamps and '|'.
        line = raw.split(' | ', 1)[-1].strip()
        if RELEVANT.search(line):
            # The verbose compiler_builtins rustc command is >10 KiB; retain
            # target, codegen flags, crate and error rather than entire cfg list.
            if 'rustc --crate-name ' in line:
                match = re.search(r'rustc --crate-name (\S+)', line)
                crate = match.group(1) if match else 'unknown'
                flags = re.findall(r'(?<!\S)(?:--target\s+\S+|-C\s+(?:target-cpu|target-feature|linker|opt-level)=\S+)', line)
                line = 'rustc crate=' + crate + ' ' + ' '.join(flags)
            if line not in seen:
                result.append(line[:1000])
                seen.add(line)
    return result[:100]

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--log', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text('\n'.join(extract(args.log.read_text(errors='replace'))) + '\n')

if __name__ == '__main__':
    main()
