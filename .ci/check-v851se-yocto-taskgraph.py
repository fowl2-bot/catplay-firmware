#!/usr/bin/env python3
"""Read-only preflight for ISSUE-87: refuse duplicate GCC/kernel Yocto tasks.

This inspects *only* a previously captured `bitbake -n -c package` log and
existing owner-owned task stamp/sstate filenames. It never invokes BitBake,
writes stamps, changes BB_HASHSERVE, or claims `do_package` completion.
"""
import argparse
import json
from pathlib import Path
import re
import sys

RUN = re.compile(r'^NOTE: Running (noexec )?task (\d+) of (\d+) \((.+?)/([^/:]+)\.bb:(do_[A-Za-z0-9_]+)\)$')
SUMMARY = re.compile(r'^NOTE: Tasks Summary: Attempted (\d+) tasks of which (\d+) didn\'t need to be rerun.*$')
CRITICAL_KERNEL = {'do_configure', 'do_compile', 'do_shared_workdir', 'do_compile_kernelmodules'}
CRITICAL_GCC = {'do_configure', 'do_compile', 'do_install', 'do_package'}


def analyze(log: str, peer_stamps: Path, peer_sstate: Path) -> dict:
    parsed = []
    noexec_indices = []
    total = None
    skipped = None
    for line in log.splitlines():
        m = RUN.fullmatch(line)
        if m:
            noexec, index, size, location, recipe, task = m.groups()
            size = int(size)
            if total is None:
                total = size
            elif total != size:
                raise ValueError('inconsistent total task graph')
            parsed.append((int(index), recipe, task, location))
            if noexec:
                noexec_indices.append(int(index))
        s = SUMMARY.fullmatch(line)
        if s:
            if total is not None and total != int(s.group(1)):
                raise ValueError('summary and task graph mismatch')
            total = int(s.group(1))
            skipped = int(s.group(2))
    if not parsed or total is None or skipped is None or len(parsed) > total:
        raise ValueError('invalid bitbake dry-run task graph')
    indices = [x[0] for x in parsed]
    if indices != sorted(set(indices)) or any(i < 1 or i > total for i in indices):
        raise ValueError('task graph contains duplicate/out-of-range task indices')
    missing = total - len(parsed)
    # BitBake omits lines for *already-current* task stamps, and explicitly
    # prints a different 'Running noexec task' line for no-op tasks. All 522
    # graph slots must therefore be accounted for as running, noexec or
    # confirmed pre-current; any extra unexplained hole is a hard block.
    unexplained = missing - skipped
    if unexplained < 0:
        raise ValueError('task graph summary claims too many current tasks')
    bad = []
    targets = []
    for idx, recipe, task, _ in parsed:
        if recipe.startswith(('gcc-cross_', 'gcc-runtime_')) and task in CRITICAL_GCC:
            bad.append({'index': idx, 'recipe': recipe, 'task': task})
        elif recipe.startswith('linux-sunxi_') and task in CRITICAL_KERNEL:
            bad.append({'index': idx, 'recipe': recipe, 'task': task})
        elif recipe.startswith('catplay-g-iphone_') and task in {'do_compile', 'do_install', 'do_package'}:
            targets.append({'index': idx, 'task': task})
    expected_targets = {'do_compile', 'do_install', 'do_package'}
    if {t['task'] for t in targets} != expected_targets:
        raise ValueError('missing the required CatPlay recipe tasks')
    peer_compiler = list(peer_stamps.rglob('*gcc-cross*/**/*do_compile.sigdata*')) if peer_stamps.is_dir() else []
    peer_compiler += list(peer_stamps.rglob('*gcc-runtime*/**/*do_compile.sigdata*')) if peer_stamps.is_dir() else []
    peer_kernel = list(peer_stamps.rglob('linux-sunxi/*do_compile.sigdata.*')) if peer_stamps.is_dir() else []
    if not peer_kernel and peer_stamps.is_dir():
        peer_kernel = [x for x in peer_stamps.rglob('*do_compile.sigdata.*') if x.parent.name == 'linux-sunxi']
    peer_sstate_gcc = [p for p in peer_sstate.rglob('sstate:gcc-cross:*') if p.is_file()] if peer_sstate.is_dir() else []
    peer_sstate_gcc += [p for p in peer_sstate.rglob('sstate:gcc-runtime:*') if p.is_file()] if peer_sstate.is_dir() else []
    peer_kernel_archives = [p for p in peer_sstate.rglob('sstate:linux-sunxi:*_compile.tar.zst') if p.is_file()] if peer_sstate.is_dir() else []
    return {
        'task_count': total,
        'visible_task_count': len(parsed),
        'noexec_task_count': len(noexec_indices),
        'already_current_unlisted_tasks': missing,
        'unexplained_task_count': unexplained,
        'unlisted_task_count': missing,
        'dryrun_preexisting_tasks': skipped,
        'dangerous_rebuild_tasks': bad,
        'catplay_recipe_tasks': targets,
        'peer_gcc_compile_sigdata_count': len(peer_compiler),
        'peer_gcc_sstate_files': len(peer_sstate_gcc),
        'peer_kernel_compile_sigdata_hashes': sorted({p.name.split('sigdata.')[-1] for p in peer_kernel}),
        'peer_kernel_compile_sstate_archive_count': len(peer_kernel_archives),
        'safe_to_execute_without_rebuild': not bad and unexplained == 0,
        'true_yocto_package_pass': False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dryrun', type=Path, required=True)
    parser.add_argument('--peer-stamps', type=Path, required=True)
    parser.add_argument('--peer-sstate', type=Path, required=True)
    parser.add_argument('--require-zero-rebuild', action='store_true')
    args = parser.parse_args()
    result = analyze(args.dryrun.read_text(errors='replace'), args.peer_stamps, args.peer_sstate)
    print(json.dumps(result, indent=2))
    if args.require_zero_rebuild and not result['safe_to_execute_without_rebuild']:
        print('BLOCK: authentic package graph schedules duplicate kernel/GCC tasks', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
