#!/usr/bin/env python3
from pathlib import Path
import re, subprocess, shutil
s=Path('/data/workspace/v851se-kernel-target-trial-20261120')
repo=s/'patch-audit-src-pre82'
e=(s/'logs/kernel-effective-env.txt').read_text(errors='replace')
def var(name):
 m=re.search(rf'^{name}="(.*?)"$',e,re.M)
 assert m,name
 return m.group(1)
paths=var('FILESPATH').split(':'); patches=[]
for item in var('SRC_URI').split():
 if not item.startswith('file://'):continue
 name=item[7:].split(';')[0]
 original=next((Path(x)/name for x in paths if (Path(x)/name).is_file()),None)
 assert original,name
 if name.endswith('.dtsi'):
  target=repo/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(original,target)
 if name.endswith('.patch'):patches.append((name,original))
assert len(patches)==93
fixed={46:'fixed-gigadevice-46.patch',62:'fixed-crypto-62.patch',79:'fixed-sun4i-79.patch',80:'fixed-hwrng-80.patch'}
for n,(name,path) in enumerate(patches[:81],1):
 if n in fixed:path=s/'tools'/fixed[n]
 r=subprocess.run([str(s/'bin/patch'),'--batch','--forward','-p1','-i',str(path)],cwd=repo,capture_output=True,text=True,timeout=20)
 if r.returncode:
  print('FAIL_AT',n,name,'stdout',r.stdout[-1100:],'stderr',r.stderr[-400:],flush=True);raise SystemExit(2)
 if n%15==0 or n==81:print('PASS',n,'of 81',name,flush=True)
print('READY_PRE82_SHA',subprocess.run(['git','-C',str(repo),'rev-parse','HEAD'],capture_output=True,text=True).stdout.strip(),flush=True)
