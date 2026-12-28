#!/usr/bin/env python3
"""Offline git-apply compatibility probe. Does NOT assert Yocto quilt success."""
from pathlib import Path
import re,subprocess,shutil,time
s=Path('/data/workspace/v851se-kernel-target-trial-20261120')
source=s/'patch-audit-src'
env=(s/'logs/kernel-effective-env.txt').read_text(errors='replace')
def var(name):
    m=re.search(rf'^{re.escape(name)}="(.*?)"$',env,re.M)
    if not m:raise RuntimeError(name)
    return m.group(1)
filespath=var('FILESPATH').split(':')
items=[]
for item in var('SRC_URI').split():
    if not item.startswith('file://'): continue
    name=item[7:].split(';')[0]
    full=next((Path(x)/name for x in filespath if (Path(x)/name).is_file()),None)
    if full is None:raise RuntimeError(f'Missing local patch source {name}')
    items.append((name,full))
for name,full in items:
    if not name.endswith('.dtsi'):continue
    dest=source/name
    dest.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(full,dest)
    print('Preinstalled DTS from effective SRC_URI:',name,flush=True)
patches=[(name,full) for name,full in items if name.endswith('.patch')]
print('PATCH_COUNT',len(patches),flush=True)
for n,(name,path) in enumerate(patches,1):
    t=time.monotonic()
    r=subprocess.run(['git','-C',str(source),'apply','--whitespace=nowarn',str(path)],text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=25)
    if r.returncode:
        print(f'PATCH_FIRST_FAILURE {n}/{len(patches)} {name}',flush=True)
        print('stderr:',r.stderr[:1500],flush=True)
        break
    if n%10==0 or n==len(patches):print(f'PATCH_PROGRESS {n}/{len(patches)} elapsed={time.monotonic()-t:.2f}s',flush=True)
else:
    print('PATCH_ALL_GIT_APPLY_PASS',flush=True)
changed=subprocess.run(['git','-C',str(source),'status','--short'],capture_output=True,text=True).stdout.splitlines()
print('modified_paths',len(changed),flush=True)
