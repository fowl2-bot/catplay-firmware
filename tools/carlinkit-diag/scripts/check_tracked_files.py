#!/usr/bin/env python3
"""Prevent accidental commits of vendor firmware, device captures, or private keys."""
from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = {'.swu', '.bin', '.img', '.dtb', '.elf', '.squashfs', '.ubi',
             '.ubifs', '.ext4', '.dump', '.flash', '.pem', '.key', '.p12',
             '.pfx', '.pcap', '.pcapng', '.zip', '.7z'}
MAX_BYTES = 1_000_000


def check_files(files: list[Path]) -> list[str]:
    problems = []
    for file in files:
        name = file.name.lower()
        if file.suffix.lower() in FORBIDDEN or name.startswith(('id_rsa', 'id_ed25519')):
            problems.append(f'forbidden binary/key/capture: {file}')
        elif file.is_file() and file.stat().st_size > MAX_BYTES:
            problems.append(f'file > {MAX_BYTES} bytes: {file}')
        elif any(part.lower().startswith('usb-') for part in file.parts[:-1]):
            problems.append(f'USB capture may contain serials: {file}')
    return problems


def main() -> None:
    paths = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).split(b'\0')
    problems = check_files([Path(x.decode('utf-8')) for x in paths if x])
    if problems:
        raise SystemExit('\n'.join(problems))
    print('Tracked file safety check passed')


if __name__ == '__main__':
    main()
