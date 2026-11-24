#!/usr/bin/env python3
"""Compare actual cross-compiled Rust and musl time32 layouts without execution."""
import argparse
from pathlib import Path
import re
import struct
import subprocess
import tempfile

KEYS = "stat_size stat_align dev ino mode nlink uid gid size mtime mtime_nsec time_t timespec_size timespec_align tv_sec tv_nsec timeval_size tv_usec pollfd sockaddr_in off_t".split()


def run(*args):
    return subprocess.check_output([str(arg) for arg in args], text=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('rustc', 'cc', 'libc', 'core', 'compiler-builtins', 'compat-headers', 'objcopy', 'readelf', 'nm', 'musl-archive'):
        parser.add_argument('--' + name, required=True, type=Path)
    a = parser.parse_args()
    source = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix='arm-musl-abi-') as temp:
        p = Path(temp)
        run(a.cc, '-I' + str(a.compat_headers), '-c', source / 'layout.c', '-o', p / 'c.o')
        run(a.rustc, '--edition', '2024', '--crate-type', 'lib', '--target', 'armv7-unknown-linux-musleabihf', '-C', 'target-cpu=cortex-a7', '-C', 'panic=abort', '--extern', f'libc={a.libc}', '--extern', f'core={a.core}', '--extern', f'compiler_builtins={a.compiler_builtins}', '-L', f'dependency={a.core.parent}', '-L', f'dependency={a.compiler_builtins.parent}', '--emit=obj', source / 'layout.rs', '-o', p / 'rust.o')
        for lang in ('c', 'rust'):
            run(a.objcopy, '--dump-section', f'.abi217={p / (lang + ".bin")}', p / (lang + '.o'))
        c, rust = [struct.unpack('<21I', (p / (lang + '.bin')).read_bytes()) for lang in ('c', 'rust')]
        for name, left, right in zip(KEYS, c, rust):
            print(f'{name}: C={left} Rust={right}')
        if c != rust or c[11] != 4:
            raise SystemExit('FAIL: layout mismatch or non-time32 mode')
        rel = run(a.readelf, '-r', p / 'rust.o')
        for sym in ('fstat', 'clock_gettime'):
            if not re.search(r'R_ARM_\w+\s+\S+\s+' + sym + r'\s*$', rel, re.M):
                raise SystemExit('FAIL: missing expected legacy relocation: ' + sym)
        symbols = run(a.nm, '-A', '--defined-only', a.musl_archive)
        for member, sym in [('fstat_time32.o', 'fstat'), ('clock_gettime32.o', 'clock_gettime')]:
            if not any(member + ':' in line and re.search(r'\sT\s+' + sym + r'$', line) for line in symbols.splitlines()):
                raise SystemExit('FAIL: missing legacy archive member: ' + member)
        print('PASS: 21 time32 ABI values and two legacy symbol bindings; no ARM execution')


if __name__ == '__main__':
    main()
