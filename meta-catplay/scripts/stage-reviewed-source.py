#!/usr/bin/env python3
"""Materialize exactly the reviewed runtime pin; never use a mutable checkout."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo', type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    layer = Path(__file__).resolve().parents[1]
    pin = json.loads((layer / 'recipes-apps/reviewed-source-pin.json').read_text())
    if pin['version'] != 1:
        raise ValueError('unsupported reviewed pin version')
    runtime = pin['runtime']
    expected = runtime['bundles']
    if set(expected) != {'catplay.tar.gz', 'catplay-g-iphone.tar.gz'}:
        raise ValueError('unexpected bundle names')
    dest = args.output_dir.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    lock_path = dest / '.reviewed-source.lock'
    with open(lock_path, 'a+', encoding='utf-8') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        with tempfile.TemporaryDirectory(prefix='.reviewed-source-', dir=dest) as tmp:
            stage = Path(tmp)
            subprocess.run(['bash', str(layer / 'scripts/create-src-bundle.sh'), str(args.repo.resolve()),
                            '--commit', runtime['commit'], '--output-dir', str(stage)], check=True)
            for name, expected_info in expected.items():
                path = stage / name
                data = path.read_bytes()
                actual = {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
                if actual != expected_info:
                    raise ValueError(f'reviewed bundle mismatch: {name}')
                with open(path, 'rb+') as fh:
                    fh.flush()
                    os.fsync(fh.fileno())
            # Both archives verified and fsynced before replacing either output.
            for name in sorted(expected):
                os.replace(stage / name, dest / name)
                print(f'Pinned {name}: {expected[name]["sha256"]}')


if __name__ == '__main__':
    main()
