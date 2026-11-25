#!/usr/bin/env python3
"""ISSUE-230: safely share existing V851SE BitBake downloads and sstate.

Offline, explicit, no BitBake, no deletion of source caches or task history.
Run --audit before and after --apply; use only while BitBake is stopped.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

ROOT = Path('/data/workspace')
PRODUCER = ROOT / 'v851se-kernel-target-trial-20261120'
CONSUMER = ROOT / 'v851se-integration-20261121-reviewed/build/issue87-yocto'
SHARED = ROOT / 'v851se-yocto-cache'
CACHE_DIRS = {'dl': 'downloads', 'sstate': 'sstate-cache'}
CONF_PATHS = {
    'kernel': PRODUCER / 'build/conf/local.conf',
    'integration': CONSUMER / 'build/conf/local.conf',
}


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        while chunk := f.read(1024*1024):
            h.update(chunk)
    return h.hexdigest()


def check_idle() -> None:
    active = []
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            cmd = (proc / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
        except (OSError, PermissionError):
            continue
        # Only actual BitBake/worker/hashequiv binaries, not shells whose text mentions them.
        # BitBake often appears as ``python3 .../bitbake/bin/bitbake-server``;
        # inspecting argv[0] alone would miss the long-lived daemon.
        argv = cmd.split()
        watched = {'bitbake', 'bitbake-worker', 'bitbake-server', 'bitbake-hashserv'}
        if any(Path(arg).name in watched or Path(arg).name.startswith('run.do_')
               for arg in argv[:3]):
            active.append((proc.name, cmd[:170]))
    if active:
        raise RuntimeError('active BitBake processes: ' + repr(active))


def walk_files(root: Path):
    for p in root.rglob('*'):
        if p.is_file() and not p.is_symlink() and not p.name.startswith('hashserv.db'):
            yield p


def source_collision_check(src: Path, target: Path) -> dict:
    output = {'new_files': 0, 'identical_files': 0, 'new_bytes': 0, 'conflicts': []}
    for f in walk_files(src):
        dest = target / f.relative_to(src)
        if dest.exists():
            if dest.is_symlink() or sha(f) != sha(dest):
                output['conflicts'].append(str(f.relative_to(src)))
            else:
                output['identical_files'] += 1
        else:
            output['new_files'] += 1
            output['new_bytes'] += f.stat().st_size
    return output


def audit() -> dict:
    result = {'canonical': str(SHARED)}
    for short, name in CACHE_DIRS.items():
        old = PRODUCER / short
        new = SHARED / name
        result[short] = {
            'producer': str(old), 'producer_symlink': old.is_symlink(),
            'canonical_exists': new.is_dir(), 'canonical': str(new),
            'same_path': old.resolve() == new.resolve() if new.exists() else False,
        }
        consumer = CONSUMER / short
        if consumer.is_dir() and new.is_dir():
            result[short]['consumer_merge'] = source_collision_check(consumer, new)
    for label, path in CONF_PATHS.items():
        contents = path.read_text()
        result[label + '_config'] = {
            'path': str(path),
            'dl_shared': f'DL_DIR = "{SHARED / "downloads"}"' in contents,
            'sstate_shared': f'SSTATE_DIR = "{SHARED / "sstate-cache"}"' in contents,
            'tmpdir_distinct': f'TMPDIR = "{PRODUCER if label == "kernel" else CONSUMER}/build/tmp"' in contents,
        }
    return result


def move_producer_to_shared() -> None:
    SHARED.mkdir(mode=0o700, exist_ok=True)
    if os.stat(PRODUCER).st_dev != os.stat(SHARED).st_dev:
        raise RuntimeError('cross-filesystem cache move forbidden')
    for oldname, newname in CACHE_DIRS.items():
        old = PRODUCER / oldname
        new = SHARED / newname
        if old.is_symlink():
            if not new.is_dir() or old.resolve() != new.resolve():
                raise RuntimeError(f'inconsistent migration symlink {old}')
            continue
        if not old.is_dir() or new.exists():
            raise RuntimeError(f'cannot migrate {old}: source missing or dest exists')
        old.rename(new)  # same-filesystem, constant-time, preserves original bytes
        try:
            old.symlink_to(new, target_is_directory=True)
        except Exception:
            new.rename(old)  # rollback before reporting failure
            raise


def additive_merge(old: Path, new: Path) -> dict:
    check = source_collision_check(old, new)
    if check['conflicts']:
        raise RuntimeError('conflicting cache filename contents: ' + repr(check['conflicts'][:5]))
    copied = 0
    for f in walk_files(old):
        dest = new / f.relative_to(old)
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        # tempfile/atomic link prevents readers seeing a partial file
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix='.cachecopy-', delete=False) as tmp:
            temporary = Path(tmp.name)
        try:
            shutil.copy2(f, temporary)
            if sha(f) != sha(temporary):
                raise ValueError('copied cache archive mismatched ' + str(f))
            if dest.exists():
                if sha(dest) != sha(f):
                    raise ValueError('concurrent changed cache entry ' + str(dest))
            else:
                os.link(temporary, dest)
                copied += 1
        finally:
            temporary.unlink(missing_ok=True)
    check['copied_files'] = copied
    return check


def rewrite_conf(label: str) -> None:
    p = CONF_PATHS[label]
    source = p.read_text()
    local_root = PRODUCER if label == 'kernel' else CONSUMER
    result = source
    for key, old, new in (
        ('DL_DIR', local_root / 'dl', SHARED / 'downloads'),
        ('SSTATE_DIR', local_root / 'sstate', SHARED / 'sstate-cache'),
    ):
        original = f'{key} = "{old}"'
        replacement = f'{key} = "{new}"'
        if original in result:
            if result.count(original) != 1:
                raise RuntimeError('ambiguous local.conf setting: '+original)
            result = result.replace(original, replacement)
        elif replacement not in result:
            raise RuntimeError('unexpected local.conf setting: '+key)
    if label == 'integration':
        expected = 'BB_HASHSERVE_DB_DIR = "${SSTATE_DIR}"'
        fixed = f'BB_HASHSERVE_DB_DIR = "{CONSUMER / "sstate"}"'
        if expected in result:
            result = result.replace(expected, fixed)
        elif fixed not in result:
            raise RuntimeError('unexpected integration hashserv DB setting')
        # The old producer cache mirror is now our own writable SSTATE_DIR.
        result = re.sub(r'^SSTATE_MIRRORS = "file://\.\* file:///data/workspace/v851se-kernel-target-trial-20261120/sstate/PATH"\n', '', result, flags=re.M)
        # SOURCE_MIRROR_URL and own-mirrors pointed at the now-shared DL_DIR.
        result = re.sub(r'^SOURCE_MIRROR_URL = "file:///data/workspace/v851se-kernel-target-trial-20261120/dl/"\n', '', result, flags=re.M)
        result = re.sub(r'^INHERIT \+= "own-mirrors"\n', '', result, flags=re.M)
    if result == source:
        return
    backup = SHARED / 'config-backups' / f'{label}-local.conf.pre-shared'
    backup.parent.mkdir(mode=0o700, exist_ok=True)
    if backup.exists() and backup.read_text() != source:
        # A retry must not overwrite the ORIGINAL pre-migration snapshot.
        assert f'DL_DIR = "{SHARED / "downloads"}"' in source, 'unexpected original backup'
    elif not backup.exists():
        backup.write_text(source)
        backup.chmod(stat.S_IMODE(p.stat().st_mode))
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=p.parent, prefix='.local.conf.', delete=False) as f:
        temp = Path(f.name)
        f.write(result)
    temp.chmod(stat.S_IMODE(p.stat().st_mode))
    os.replace(temp, p)


def apply() -> dict:
    check_idle()
    # Check consumer filename collisions BEFORE moving or changing configs.
    for short in CACHE_DIRS:
        src = CONSUMER / short
        dst = SHARED / CACHE_DIRS[short]
        compare = dst if dst.is_dir() else PRODUCER / short
        if src.is_dir():
            report = source_collision_check(src, compare)
            if report['conflicts']:
                raise RuntimeError('will not overwrite shared cache conflicts: '+repr(report['conflicts'][:5]))
    move_producer_to_shared()
    merged = {short: additive_merge(CONSUMER / short, SHARED / dst) for short, dst in CACHE_DIRS.items()}
    rewrite_conf('kernel')
    rewrite_conf('integration')
    result = audit()
    if not all(result[n + '_config']['dl_shared'] and result[n + '_config']['sstate_shared'] for n in ('kernel', 'integration')):
        raise RuntimeError('post migration configs failed')
    return {'merged': merged, **result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='user-authorised migration and local.conf change')
    args = parser.parse_args()
    print(json.dumps(apply() if args.apply else audit(), sort_keys=True, indent=2))

if __name__ == '__main__':
    main()
