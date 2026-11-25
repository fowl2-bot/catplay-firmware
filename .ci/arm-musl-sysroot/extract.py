#!/usr/bin/env python3
"""Verify the signed, pinned APK v2 inputs and extract into a new private root.

No apk installation, archive scripts, device nodes or host package execution.
"""
import argparse
import base64
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import struct
import subprocess
import tarfile
import tempfile
from plan import KEY, ROOTS, REPOS, read_verified_index, parse_indices, closure, gunzip_member


def split_member(raw, limit):
    body, remaining = gunzip_member(raw, limit)
    return raw[:len(raw)-len(remaining)], body, remaining


def verify_apk(raw, d, key):
    if len(raw) != int(d['S']):
        raise ValueError('wrong APK size')
    _, signature_tar, rest = split_member(raw, 65536)
    control, control_tar, data = split_member(rest, 1_000_000)
    if 'Q1' + base64.b64encode(hashlib.sha1(control).digest()).decode() != d['C']:
        raise ValueError('wrong indexed control checksum')
    with tarfile.open(fileobj=io.BytesIO(signature_tar), mode='r:') as tar:
        members = tar.getmembers()
        if len(members) != 1 or members[0].name != '.SIGN.RSA.' + KEY or not members[0].isfile() or members[0].size != 512:
            raise ValueError('unexpected APK signature')
        signature = tar.extractfile(members[0]).read()
    with tempfile.TemporaryDirectory() as temp:
        sig = Path(temp) / 'sig'; sig.write_bytes(signature)
        subprocess.run(['openssl','dgst','-sha1','-verify',str(key),'-signature',str(sig)], input=control, stdout=subprocess.PIPE, check=True)
    with tarfile.open(fileobj=io.BytesIO(control_tar), mode='r:') as tar:
        members = tar.getmembers()
        if len(members) != 1 or members[0].name != '.PKGINFO' or not members[0].isfile():
            raise ValueError('unexpected control member or install script')
        fields = {}
        for line in tar.extractfile(members[0]).read().decode().splitlines():
            if line and not line.startswith('#'):
                k, v = line.split(' = ', 1)
                if k in ('pkgname','pkgver','arch','datahash','size') and k in fields:
                    raise ValueError('duplicate control field')
                fields[k] = v
    if any(fields[k] != d[v] for k, v in [('pkgname','P'),('pkgver','V'),('arch','A'),('size','I')]):
        raise ValueError('package metadata mismatch')
    if hashlib.sha256(data).hexdigest() != fields['datahash']:
        raise ValueError('data checksum mismatch')
    _, payload, trailing = split_member(data, 60_000_000)
    if trailing:
        raise ValueError('extra payload members')
    return payload


def safe_name(name):
    p = PurePosixPath(name)
    if not name or name.startswith('/') or any(x in ('', '.', '..') for x in name.split('/')) or str(p) != name or any(ord(c)<32 for c in name):
        raise ValueError('unsafe path: ' + repr(name))
    return p


def safe_link(name, target):
    if not target or target.startswith('/') or any(ord(c)<32 for c in target):
        raise ValueError('unsafe symlink target')
    # Only a leading series of parent traversals is permitted; reject
    # symlink-dependent x/../y resolution and malformed components.
    parts = target.split("/")
    while parts and parts[0] == "..":
        parts.pop(0)
    if not parts or any(x in ("", ".", "..") for x in parts):
        raise ValueError("unsafe symlink components")
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
    safe_name(joined)
    return joined


def collect(payload, dirs, files, links):
    with tarfile.open(fileobj=io.BytesIO(payload), mode='r:') as tar:
        for m in tar:
            name = str(safe_name(m.name))
            if m.isdir():
                if name in files or name in links:
                    raise ValueError('directory collision')
                dirs.add(name)
            else:
                if name in dirs or name in files or name in links:
                    raise ValueError('path collision')
                if m.isfile() and not m.issparse():
                    files[name] = (tar.extractfile(m).read(), m.mode & 0o755)
                elif m.issym():
                    safe_link(name, m.linkname)
                    links[name] = m.linkname
                else:
                    raise ValueError('unsupported archive member')


def validate_tree(dirs, files, links):
    leaves = set(files) | set(links)
    for name in dirs | leaves:
        for parent in PurePosixPath(name).parents:
            if str(parent) in leaves:
                raise ValueError('non-directory ancestor')
    for name, target in links.items():
        seen = {name}
        dest = safe_link(name, target)
        while dest in links:
            if dest in seen:
                raise ValueError('cyclic link')
            seen.add(dest)
            dest = safe_link(dest, links[dest])
        if dest not in files and dest not in dirs:
            raise ValueError('dangling link')


def extract(index_dir, output):
    if output.exists() or output.is_symlink():
        raise ValueError('output must not exist')
    key = index_dir / KEY
    verified = {r: read_verified_index(index_dir / (r + '.index.tar.gz'), key) for r in REPOS}
    pin = json.loads(Path(__file__).with_name("alpine-v3.23-armv7-plan.json").read_text())
    if {r: value[1] for r, value in verified.items()} != pin["index_sha256"]:
        raise ValueError("index differs from reviewed pin")
    indices = {r: value[0] for r, value in verified.items()}
    selected = closure(*parse_indices(indices), ROOTS)
    if sum(int(d['S']) for d in selected) > 25_000_000:
        raise ValueError('package size budget')
    dirs, files, links, report = set(), {}, {}, []
    for d in selected:
        if not re.fullmatch(r'[A-Za-z0-9_.+~-]+', d['P']+'-'+d['V']):
            raise ValueError('invalid package filename')
        apk = index_dir / 'apks' / (d['P']+'-'+d['V']+'.apk')
        if apk.stat().st_size != int(d['S']):
            raise ValueError('APK size mismatch')
        raw = apk.read_bytes()
        collect(verify_apk(raw, d, key), dirs, files, links)
        if sum(len(body) for body, _ in files.values()) > 50_000_000:
            raise ValueError("extracted file budget")
        report.append({'name':apk.name,'sha256':hashlib.sha256(raw).hexdigest()})
    validate_tree(dirs, files, links)
    if sum(len(body) for body, _ in files.values()) != sum(int(d["I"]) for d in selected):
        raise ValueError("extracted size differs from signed index")
    elf = []
    objects = []
    for name, (data, _) in files.items():
        if data.startswith(b'\x7fELF'):
            if data[:7] != b'\x7fELF\x01\x01\x01' or struct.unpack_from('<H',data,18)[0] != 40:
                raise ValueError('non-ARM ELF: ' + name)
            flags = struct.unpack_from('<I',data,36)[0]
            if struct.unpack_from("<H", data, 16)[0] == 1:
                if flags & 0xff000000 != 0x05000000:
                    raise ValueError("non-EABI5 object: " + name)
                objects.append(name)
                continue
            if flags & 0xff000400 != 0x05000400:
                raise ValueError('non-hard-float EABI5 ELF: ' + name)
            elf.append(name)
    # Fresh directory, private owner-only permission; write regular files first,
    # and only then relative symlinks, so no archive-controlled path is followed.
    output.mkdir(mode=0o700)
    for name in sorted(dirs):
        (output / name).mkdir(parents=True, exist_ok=True)
    for name, (data, mode) in files.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as f:
            f.write(data)
        path.chmod(mode & 0o700)
    for name, target in links.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)
    return {'packages':report,'files':len(files),'symlinks':len(links),'arm_hard_float_elf':sorted(elf),'arm_eabi5_objects':sorted(objects),'file_bytes':sum(len(data) for data,_ in files.values())}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('index_dir', type=Path)
    p.add_argument('output', type=Path)
    a = p.parse_args()
    print(json.dumps(extract(a.index_dir,a.output), indent=2,sort_keys=True))


if __name__ == '__main__':
    main()
