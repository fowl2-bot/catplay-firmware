#!/usr/bin/env python3
"""Strictly offline verification of commands required for stock V851SE USB trial.

Requires the SHA256-pinned original SquashFS image; never executes the target
firmware, contacts dongle, mounts image, prints private paths or embeds binaries.
Symlink presence verifies a path, NOT applet compile/runtime readiness: verify
BusyBox applets separately in a local ARM emulator before any device test.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import subprocess
import sys

ROOTFS_SHA256 = 'fd551910bee12595ac5fd9d85f7cc38c200fdafb4b970e807af1fb592a4733bd'
ROOTFS_BYTES = 12976128
# Every external command used by the vetted shell script. `printf`, `:`,
# `test`/`[`, `kill`, `trap`, `set`, `return`, `exit`, `command` are shell builtins
# and must additionally be checked with stock BusyBox ash under a local emulator.
REQUIRED = {
    'sh': 'bin/sh',
    'cat': 'bin/cat',
    'date': 'bin/date',
    'grep': 'bin/grep',
    'ln': 'bin/ln',
    'mkdir': 'bin/mkdir',
    'mount': 'bin/mount',
    'pidof': 'bin/pidof',
    'rm': 'bin/rm',
    'rmdir': 'bin/rmdir',
    'sleep': 'bin/sleep',
    'umount': 'bin/umount',
    'uname': 'bin/uname',
    'killall': 'usr/bin/killall',
    'setsid': 'usr/bin/setsid',
}
EXTRA = ('bin/adbd', 'bin/busybox')
NOT_INSTALLED = ('bin/id', 'usr/bin/id', 'bin/nohup', 'usr/bin/nohup')
SECTIONS = ('bin', 'sbin', 'usr/bin', 'usr/sbin')


def exact_source(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != ROOTFS_BYTES:
        raise ValueError('wrong stock image size/type')
    digest=hashlib.sha256()
    with path.open('rb') as source:
        for b in iter(lambda: source.read(1024*1024), b''):
            digest.update(b)
    if digest.hexdigest() != ROOTFS_SHA256:
        raise ValueError('stock image hash mismatch')


def parse_listing(lines):
    entries={}
    for line in lines:
        if 'squashfs-root/' not in line:
            continue
        suffix=line.split('squashfs-root/',1)[1]
        path,sep,target=suffix.partition(' -> ')
        if not re.fullmatch(r'(?:bin|sbin|usr/bin|usr/sbin)/[A-Za-z0-9._+-]+',path):
            continue
        if path in entries:
            raise ValueError('duplicate image entry')
        if sep:
            resolved=posixpath.normpath('/'+posixpath.join(posixpath.dirname(path),target))
            entries[path]=('symlink',resolved)
        else:
            entries[path]=('regular',None)
    return entries


def inspect(entries):
    result={}
    for app,path in REQUIRED.items():
        result[app]={
            'image_path': '/'+path,
            'present_and_points_to_busybox': entries.get(path)==('symlink','/bin/busybox'),
        }
    extras={k:entries.get(k)==('regular',None) for k in EXTRA}
    missing_absent={k:k not in entries for k in NOT_INSTALLED}
    # Every dependency must exist before any real device trial. Emulator
    # confirmation is a second, independent prerequisite, not inferred here.
    return {
        'stock_image_sha256_verified': True,
        'external_commands': result,
        'required_elf_and_busybox_present': extras,
        'known_missing_command_links': missing_absent,
        'all_image_path_checks_pass': all(v['present_and_points_to_busybox'] for v in result.values()) and all(extras.values()) and all(missing_absent.values()),
        'runtime_path_verified': False,
        'compiled_applets_verified': False,
        'device_usb_change_authorised_by_this_report': False,
    }


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--rootfs',required=True,type=Path)
    args=ap.parse_args(argv)
    try:
        exact_source(args.rootfs)
        lines=[]
        for section in SECTIONS:
            p=subprocess.run(['unsquashfs','-ll',str(args.rootfs),section],
                             capture_output=True,text=True,check=False,timeout=30)
            if p.returncode != 0 or len(p.stdout)>1000000:
                raise ValueError('image listing incomplete')
            lines.extend(p.stdout.splitlines())
        output=inspect(parse_listing(lines))
        print(json.dumps(output,indent=2,sort_keys=True))
        return 0 if output['all_image_path_checks_pass'] else 3
    except (OSError,ValueError,subprocess.SubprocessError):
        print('Exact stock command inventory unavailable/invalid; no paths or private bytes disclosed',file=sys.stderr)
        return 2


if __name__=='__main__':
    sys.exit(main())
