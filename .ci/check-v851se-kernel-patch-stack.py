#!/usr/bin/env python3
"""Replay the effective Yocto Linux patch series against a pinned clean checkout.

Offline source-compatibility gate only: this does NOT execute BitBake's quilt
``do_patch`` task, configure Linux, compile ARM output, or validate hardware.
"""
import argparse
from pathlib import Path
import re
import shutil
import subprocess


def effective_var(contents: str, name: str) -> str:
    values = re.findall(rf'^{re.escape(name)}="(.*)"$', contents, re.M)
    if len(values) != 1:
        raise ValueError(f'exactly one effective {name}= value required')
    return values[0]


def run(argv: list[str], *, cwd: Path | None = None) -> str:
    result = subprocess.run(argv, cwd=cwd, check=True, text=True,
                            capture_output=True, timeout=45)
    return result.stdout.strip()


def check_stack(env_file: Path, source: Path, output: Path, patch_bin: str) -> None:
    env = env_file.read_text()
    rev = effective_var(env, 'SRCREV')
    if not re.fullmatch(r'[a-f0-9]{40}', rev):
        raise ValueError(f'invalid pinned Linux SRCREV: {rev!r}')
    if run(['git', '-C', str(source), 'rev-parse', 'HEAD']) != rev:
        raise ValueError('source checkout HEAD does not match effective Linux SRCREV')
    if run(['git', '-C', str(source), 'status', '--porcelain']):
        raise ValueError('pinned source checkout must be clean')
    if output.exists():
        raise ValueError('disposable output directory must not exist')
    output.parent.mkdir(parents=True, exist_ok=True)

    filepaths = effective_var(env, 'FILESPATH').split(':')
    patches: list[tuple[str, Path]] = []
    staged_dtsis: list[tuple[str, Path]] = []
    for uri in effective_var(env, 'SRC_URI').split():
        if not uri.startswith('file://'):
            continue
        name = uri[7:].split(';', 1)[0]
        resolved = next((Path(folder) / name for folder in filepaths
                         if (Path(folder) / name).is_file()), None)
        if resolved is None:
            raise ValueError(f'missing kernel source entry from FILESPATH: {name}')
        if name.endswith('.patch'):
            patches.append((name, resolved))
        elif name in ('arch/riscv/boot/dts/allwinner/sun300i-v821b.dtsi',
                      'arch/arm/boot/dts/allwinner/sun8i-v853.dtsi'):
            staged_dtsis.append((name, resolved))
    if not patches:
        raise ValueError('kernel SRC_URI contains no patches')

    run(['git', 'clone', '--shared', '--no-hardlinks', '--no-checkout',
         '--quiet', str(source), str(output)])
    run(['git', '-C', str(output), '-c', 'advice.detachedHead=false',
         'checkout', '--quiet', '--detach', rev])
    for name, path in staged_dtsis:
        dest = output / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)

    fuzzy: list[str] = []
    for index, (name, path) in enumerate(patches, 1):
        result = subprocess.run([patch_bin, '--batch', '--forward', '-p1',
                                 '-i', str(path)], cwd=output,
                                text=True, capture_output=True, timeout=45)
        if result.returncode:
            raise RuntimeError(f'patch {index}/{len(patches)} {name} rejected:\n'
                               f'{result.stdout[-1500:]}\n{result.stderr[-500:]}')
        if 'fuzz ' in result.stdout:
            fuzzy.append(f'{index}:{name}')
    rejects = list(output.rglob('*.rej'))
    if rejects:
        raise RuntimeError(f'unexpected reject file(s): {rejects[:5]}')
    print(f'PASS: {len(patches)}/{len(patches)} effective Linux patches applied '
          f'to pinned {rev}; {len(staged_dtsis)} pre-installed DT includes; '
          f'{len(fuzzy)} patches used GNU fuzz')
    print('Compatibility only; production BitBake quilt/ARM compile is not proven.')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bitbake-env', required=True, type=Path)
    parser.add_argument('--kernel-source', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--patch-tool', default='patch')
    args = parser.parse_args()
    try:
        check_stack(args.bitbake_env, args.kernel_source, args.output_dir,
                    args.patch_tool)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f'FAIL: {exc}\n')


if __name__ == '__main__':
    main()
