#!/usr/bin/env python3
"""Run every self-contained offline Cedrus host check.

No device, kernel build or boot is involved. Each check is an existing
host-only regression or evidence verifier; this runner only sequences
them and reports one reproducible result.

test-guard-iova.py compiles the exact patched ARM allocator from a kernel
source tree, so it runs only when --kernel-source points at one.

    python3 tools/cedrus-driver-tests/run-host-validation.py
    python3 tools/cedrus-driver-tests/run-host-validation.py --list
    python3 tools/cedrus-driver-tests/run-host-validation.py --only buffer-index
    python3 tools/cedrus-driver-tests/run-host-validation.py --kernel-source /path/to/linux
"""
import argparse
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
PYTHON = sys.executable

CHECKS = [
    ("budget", "tools/cedrus-budget/test-budget.py"),
    ("smoke-host", "tools/cedrus-smoke/test-host.py"),
    ("smoke-headers", "tools/cedrus-smoke/test-captured-headers.py"),
    ("color-evidence", "tools/cedrus-color-lab/verify-evidence.py"),
    ("dashboard-evidence", "tools/cedrus-dashboard-lab/verify-evidence.py"),
    ("buffer-index", "tools/cedrus-driver-tests/test-buffer-index.py"),
    ("decoder-evidence", "tools/cedrus-driver-tests/test-decoder-evidence.py"),
    ("encoder-geometry", "tools/cedrus-driver-tests/test-encoder-geometry.py"),
    ("e230-trace", "tools/cedrus-driver-tests/test-e230-trace.py"),
    ("header-port", "tools/cedrus-driver-tests/test-header-port.py"),
    ("para1-width", "tools/cedrus-driver-tests/test-para1-width.py"),
    ("qsub-padding", "tools/cedrus-driver-tests/test-qsub-padding.py"),
    ("rgba-rejected", "tools/cedrus-driver-tests/test-rgba-rejected.py"),
    ("rgba-tail-probe", "tools/cedrus-driver-tests/test-rgba-tail-probe.py"),
]
KERNEL_CHECK = ("guard-iova", "tools/cedrus-driver-tests/test-guard-iova.py")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", action="store_true", help="list check names and exit")
    parser.add_argument("--only", action="append", default=[], metavar="NAME",
                        help="run only this check (repeatable)")
    parser.add_argument("--kernel-source", type=pathlib.Path,
                        help="patched Linux tree for guard-iova")
    args = parser.parse_args()
    if args.list:
        for name, _ in CHECKS:
            print(name)
        print(f"{KERNEL_CHECK[0]} (requires --kernel-source)")
        return 0
    selected = [c for c in CHECKS if not args.only or c[0] in args.only]
    unknown = set(args.only) - {c[0] for c in CHECKS} - {KERNEL_CHECK[0]}
    if unknown:
        parser.error(f"unknown check(s): {', '.join(sorted(unknown))}")
    skipped = []
    if not args.only or KERNEL_CHECK[0] in args.only:
        if args.kernel_source:
            selected.append((KERNEL_CHECK[0], KERNEL_CHECK[1],
                             str(args.kernel_source)))
        else:
            skipped.append(KERNEL_CHECK[0])
    failures = []
    for name, script, *extra in selected:
        command = [PYTHON, script, *extra]
        started = time.monotonic()
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
        elapsed = time.monotonic() - started
        if result.returncode:
            failures.append(name)
            print(f"FAIL {name} ({elapsed:.1f}s): {' '.join(command)}")
            sys.stdout.write(result.stdout)
            sys.stderr.write(result.stderr)
        else:
            print(f"PASS {name} ({elapsed:.1f}s)")
    for name in skipped:
        print(f"SKIP {name} (pass --kernel-source to run)")
    print(f"{len(selected) - len(failures)}/{len(selected)} checks passed"
          + (f", {len(skipped)} skipped" if skipped else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
