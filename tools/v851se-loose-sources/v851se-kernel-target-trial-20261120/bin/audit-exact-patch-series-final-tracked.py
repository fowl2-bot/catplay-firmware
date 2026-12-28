#!/usr/bin/env python3
"""GNU patch compatibility continuation from 26 strict patches; not BitBake success."""
from pathlib import Path
import re, subprocess
s=Path('/data/workspace/v851se-kernel-target-trial-20261120')
source=s/'patch-audit-final-tracked'
env=(s/'logs/kernel-effective-env.txt').read_text(errors='replace')
def var(name):
 m=re.search(rf'^{re.escape(name)}="(.*?)"$',env,re.M)
 assert m,name
 return m.group(1)
paths=var('FILESPATH').split(':')
patches=[]
for tok in var('SRC_URI').split():
 if not tok.startswith('file://'):continue
 name=tok[7:].split(';')[0]
 if not name.endswith('.patch'):continue
 path=next((Path(x)/name for x in paths if (Path(x)/name).is_file()),None)
 assert path,name
 patches.append((name,path))
assert len(patches)==93,len(patches)
for number,(name,path) in enumerate(patches[:],1):
 try:
  r=subprocess.run([str(s/'bin/patch'),'--batch','--forward','-p1','-i',str(path)],cwd=source,text=True,capture_output=True,timeout=25)
 except subprocess.TimeoutExpired:
  print('PATCH_TIMEOUT',number,name,flush=True)
  break
 if r.returncode:
  print('PATCH_FIRST_FAILURE',number,name,'exit',r.returncode,flush=True)
  print('stdout:',r.stdout[-1600:],flush=True)
  print('stderr:',r.stderr[-700:],flush=True)
  break
 lines=[x.strip() for x in r.stdout.splitlines() if 'fuzz' in x or 'offset' in x]
 if lines: print('FUZZ_OR_OFFSET',number,name,'; '.join(lines)[:380],flush=True)
 if number%10==0 or number==len(patches):print('PATCH_PROGRESS',number,len(patches),name,flush=True)
else:
 print('ALL_93_GNU_PATCHES_APPLY',flush=True)
changes=subprocess.run(['git','-C',str(source),'status','--short'],capture_output=True,text=True).stdout.splitlines()
print('CHANGED_PATHS',len(changes),flush=True)
