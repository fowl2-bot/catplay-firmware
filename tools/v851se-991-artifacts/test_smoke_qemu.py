#!/usr/bin/env python3
"""Run smoke-run.sh under the diag7 busybox (qemu-arm). Not target proof.

Usage: test_smoke_qemu.py PACKAGE_DIR BUSYBOX
The ARM loader is replaced by a host wrapper (no binfmt), so SHA256SUMS is
regenerated in the throwaway copy and find_app's pattern is widened.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

QEMU = "/data/workspace/nv12-bench-879/qemu-smoke/extract/usr/bin/qemu-arm"
pkg, busybox = sys.argv[1], sys.argv[2]
tmp = tempfile.mkdtemp(prefix="smokeq.")
root = f"{tmp}/c2a"
path = f"{tmp}/path"
os.makedirs(path)
shutil.copytree(f"{pkg}/stage", root)
applets = subprocess.check_output([QEMU, busybox, "--list"], text=True).split()
for name in applets + ["busybox"]:
    argv0 = "" if name == "busybox" else f"-0 {name} "
    with open(f"{path}/{name}", "w") as f:
        f.write(f'#!/bin/sh\nexec {QEMU} {argv0}{busybox} "$@"\n')
    os.chmod(f"{path}/{name}", 0o755)

real = f"{tmp}/real-libc.so"
shutil.move(f"{root}/lib/libc.so", real)
with open(f"{root}/lib/libc.so", "w") as f:
    f.write(f'#!/bin/sh\nexec {QEMU} -E LD_LIBRARY_PATH={root}/lib {real} "$@"\n')
os.chmod(f"{root}/lib/libc.so", 0o755)

toml = f"{root}/run/c2a-A.toml"
text = open(toml).read().replace("/mnt/c2a", root)
open(toml, "w").write(text)
script = f"{root}/smoke-run.sh"
text = open(script).read().replace('*"$R/lib/libc.so $R/bin/catplay_c2a"*', '*"real-libc.so $R/bin/catplay_c2a"*')
open(script, "w").write(text)


def sums():
    names = [line.split()[1] for line in open(f"{pkg}/stage/SHA256SUMS")]
    with open(f"{root}/SHA256SUMS", "w") as f:
        for n in names:
            f.write(f"{hashlib.sha256(open(f'{root}/{n}', 'rb').read()).hexdigest()}  {n}\n")


sums()
env = {"PATH": path, "C2A_ROOT": root}


def sh(*args, script_path=script):
    out = subprocess.run([f"{path}/sh", script_path, *args], env=env, capture_output=True, text=True, timeout=90)
    print(f"##### {' '.join(args)} rc={out.returncode}\n{out.stdout}{out.stderr}")
    return out


run = sh("run", "A")
for want in ("stage_hash=ok", "alive_full_window=yes", "app_gone=ok", "Started", "RUN_DONE"):
    assert want in run.stdout, want

# negative cases: tampered, extra and symlinked stage files must all be refused
config_b = open(f"{root}/run/c2a-B.toml").read()
open(f"{root}/run/c2a-B.toml", "a").write("#x\n")
assert "SMOKE_FAIL stage_hash" in sh("run", "A").stdout
open(f"{root}/run/c2a-B.toml", "w").write(config_b)
open(f"{root}/lib/extra.so", "w").write("x")
assert "SMOKE_FAIL stage_hash" in sh("run", "A").stdout
os.remove(f"{root}/lib/extra.so")
os.symlink("libopus.so.0", f"{root}/lib/link")
assert "SMOKE_FAIL stage_hash" in sh("run", "A").stdout
os.remove(f"{root}/lib/link")

assert "SMOKE_FAIL clean_from_stage" in sh("clean").stdout
copy = f"{tmp}/smoke-run.sh"
shutil.copy(script, copy)
assert "CLEAN_DONE" in sh("clean", script_path=copy).stdout
print("ALL_PASS", tmp)
