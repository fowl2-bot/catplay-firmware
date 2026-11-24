#!/usr/bin/env python3
"""Verify Alpine v3.23 ARMv7 indexes and plan an exact dependency closure.

No package installation or execution. This is deliberately not an apk solver:
ambiguous providers, conflicts and non-equality constraints fail closed.
"""
import argparse
import collections
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import zlib

KEY = 'alpine-devel@lists.alpinelinux.org-616adfeb.rsa.pub'
KEY_SHA256 = '45d409999dd3e16dfce19757fc48f238ae775d17ca319e08e474a471f1ab6521'
ROOTS = 'musl-dev linux-headers libgcc libstdc++ dbus-dev openssl-dev libyuv libyuv-dev libjpeg-turbo-dev x264-dev opus-dev libusb-dev pixman-dev'.split()
REPOS = ('main', 'community')


def gunzip_member(data, maximum):
    stream = zlib.decompressobj(31)
    result = stream.decompress(data, maximum + 1)
    if not stream.eof or len(result) > maximum:
        raise ValueError('incomplete or oversized gzip member')
    return result, stream.unused_data


def read_verified_index(path, key):
    if path.stat().st_size > 25_000_000:
        raise ValueError('oversized index')
    raw = path.read_bytes()
    sig_tar, signed = gunzip_member(raw, 65536)
    with tarfile.open(fileobj=io.BytesIO(sig_tar), mode='r:') as archive:
        members = archive.getmembers()
        if len(members) != 1 or members[0].name != '.SIGN.RSA.' + KEY or not members[0].isfile() or members[0].size != 512:
            raise ValueError('unexpected index signature member')
        signature = archive.extractfile(members[0]).read()
    der = subprocess.check_output(['openssl', 'pkey', '-pubin', '-in', str(key), '-outform', 'DER'])
    if hashlib.sha256(der).hexdigest() != KEY_SHA256:
        raise ValueError('wrong index public key')
    with tempfile.TemporaryDirectory() as temp:
        sig = Path(temp) / 'signature'
        sig.write_bytes(signature)
        subprocess.run(['openssl', 'dgst', '-sha1', '-verify', str(key), '-signature', str(sig)], input=signed, stdout=subprocess.PIPE, check=True)
    payload, trailing = gunzip_member(signed, 20_000_000)
    if trailing:
        raise ValueError('unexpected extra index gzip members')
    with tarfile.open(fileobj=io.BytesIO(payload), mode='r:') as archive:
        member = archive.getmember('APKINDEX')
        if not member.isfile():
            raise ValueError('invalid index member')
        content = archive.extractfile(member).read().decode('utf-8')
    return content, hashlib.sha256(raw).hexdigest()


def parse_indices(indices):
    packages = {}
    providers = collections.defaultdict(set)
    for repo, content in indices.items():
        for block in content.strip().split('\n\n'):
            if not block:
                continue
            fields = dict(line.split(':', 1) for line in block.splitlines())
            n = fields['P']
            identity = (n, fields['V'], repo)
            if fields['A'] not in ('armv7', 'noarch') or identity in packages:
                raise ValueError('wrong architecture or duplicate package: ' + n)
            packages[identity] = fields | {'repo': repo}
            providers[n].add((identity, fields['V']))
            for item in fields.get('p', '').split():
                alias, _, version = item.partition('=')
                providers[alias].add((identity, version))
    return packages, providers


def closure(packages, providers, roots):
    queue = collections.deque(roots)
    selected = set()
    selected_names = {}
    while queue:
        dep = queue.popleft()
        match = re.fullmatch(r'([A-Za-z0-9_+./:-]+)(?:=([^<>=~]+))?', dep)
        if not match:
            raise ValueError('unsupported constraint or conflict: ' + dep)
        name, version = match.groups()
        candidates = {n for n, v in providers.get(name, ()) if version is None or v == version}
        if len(candidates) != 1:
            raise ValueError(f'unresolved or ambiguous dependency {dep}: {sorted(candidates)}')
        n = candidates.pop()
        if n[0] in selected_names and selected_names[n[0]] != n:
            raise ValueError("conflicting package versions: " + n[0])
        selected_names[n[0]] = n
        if n not in selected:
            selected.add(n)
            queue.extend(packages[n].get('D', '').split())
    return [packages[n] for n in sorted(selected)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index_dir', type=Path)
    args = parser.parse_args()
    indices, hashes = {}, {}
    for repo in REPOS:
        indices[repo], hashes[repo] = read_verified_index(args.index_dir / (repo + '.index.tar.gz'), args.index_dir / KEY)
    selected = closure(*parse_indices(indices), ROOTS)
    result = {'release': 'v3.23', 'architecture': 'armv7', 'index_sha256': hashes, 'key_der_sha256': KEY_SHA256, 'roots': ROOTS, 'compressed_bytes': sum(int(d['S']) for d in selected), 'installed_bytes': sum(int(d['I']) for d in selected), 'packages': [{'repo': d['repo'], 'name': d['P'], 'version': d['V'], 'architecture': d['A'], 'apk_control_checksum': d['C'], 'compressed_bytes': int(d['S']), 'installed_bytes': int(d['I']), 'dependencies': d.get('D', '').split()} for d in selected]}
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
