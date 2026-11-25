from pathlib import Path
import fcntl,os,subprocess,signal,time,sys
sys.path.insert(0, '/data/workspace/v851se-integration-20261121-reviewed/.ci/yocto')
from private_child_scope import become_subreaper, drain_children, children
become_subreaper()
stop=False
def on_stop(sig,frame):
 global stop
 stop=True
signal.signal(signal.SIGTERM,on_stop)
signal.signal(signal.SIGINT,on_stop)
os.umask(0o022)
K=Path('/data/workspace/v851se-kernel-target-trial-20261120')
P=Path('/data/workspace/v851se-integration-20261121-reviewed/build/issue87-yocto')
assert P.is_dir() and (P/'overlay/meta-catplay').resolve()==Path('/data/workspace/v851se-integration-20261121-reviewed/meta-catplay')
boot=Path('/data/workspace/v851se-boot-local-toolchain/extract')
env=os.environ.copy()
env.update({'PATH':f'{K}/bin:{K}/src/bitbake/bin:{K}/src/openembedded-core/scripts:'+env.get('PATH',''),
'LD_LIBRARY_PATH':f'{boot}/usr/lib/x86_64-linux-gnu:{K}/tools/host/usr/lib/x86_64-linux-gnu',
'PYTHONPATH':f'{K}/tools/python:{K}/src/bitbake/lib','PYTHONDONTWRITEBYTECODE':'1','LOCPATH':f'{K}/tools/locale',
'LANG':'en_US.UTF-8','LC_ALL':'en_US.UTF-8','BB_ENV_PASSTHROUGH_ADDITIONS':'LOCPATH PYTHONPATH LD_LIBRARY_PATH PYTHONDONTWRITEBYTECODE',
'BBPATH':str(P/'build'),'BUILDDIR':str(P/'build'), 'BB_SERVER_TIMEOUT':'10'})
lock=os.open(K/'locks/kernel-bitbake.lock',os.O_RDONLY)
try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:print('OS kernel build lock BUSY',flush=True);sys.exit(3)
assert os.statvfs(P).f_bavail*os.statvfs(P).f_frsize>50*1024**3
# Refuse to attach to an existing private cooker: subreaping only covers our own descendants.
for proc in Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  args=(proc/'cmdline').read_bytes().split(b'\0')
  if any(a.endswith(b'/bitbake-server') for a in args) and any(str(P/'build').encode() in a for a in args):
   raise RuntimeError('existing private cooker '+proc.name)
 except (FileNotFoundError,ProcessLookupError,PermissionError):pass
mode=sys.argv[1]
commands={'clang-signatures':['bitbake','-S','none','-c','populate_sysroot','clang-cross-arm'],'llvm-unpack':['bitbake','-c','unpack','llvm-project-source'],'popt-fetch':['bitbake','-c','fetch','popt'],'popt-fetch':['bitbake','-c','fetch','popt'],'transitive-fetch':['bitbake','-c','fetch','libmpc-native','libbsd','libmd','libnl','libpcre2','libgcrypt','libarchive'],'cmake':['bitbake','-c','populate_sysroot','cmake-native'],'mpfr-fetch':['bitbake','-c','fetch','mpfr-native'],'regdb':['bitbake','-c','packagedata','wireless-regdb'],'busybox-install':['bitbake','-c','install','busybox'],'userland-fetch':['bitbake','-c','fetch','busybox','hostapd','bluez5','dbus','wireless-regdb'],'pkgdata':['bitbake','-c','packagedata','aic8800','carlinkit-mini-nvram'],'userland-dry':['bitbake','-n','-c','package','busybox','hostapd','bluez5','dbus','wireless-regdb'],'fetch':['bitbake','-c','fetch','aic8800','dos2unix-native'],'nvram':['bitbake','-c','package','carlinkit-mini-nvram'],'package':['bitbake','-c','package','aic8800'],'elfutils':['bitbake','-c','fetch','elfutils-native'],'nvram-install':['bitbake','-c','install','carlinkit-mini-nvram'],'dos2unix':['bitbake','-c','populate_sysroot','dos2unix-native']}
command=commands[mode]
log=P/'logs'/('issue256-'+mode+'-'+time.strftime('%H%M%S')+'.txt')
print('START',command,log,flush=True)
deadline=time.monotonic()+int(sys.argv[2])
assert 10<=int(sys.argv[2])<=600
ret=124
with log.open('w') as f:
 p=subprocess.Popen(command,cwd=P/'build',env=env,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
 try:
  while p.poll() is None and not stop and time.monotonic()<deadline:
   mem=int(next(l.split()[1] for l in Path('/proc/meminfo').read_text().splitlines() if l.startswith('MemAvailable:')))
   psi=Path('/proc/pressure/memory').read_text().splitlines()
   full=float(psi[1].split()[1].split('=')[1]); some=float(psi[0].split()[1].split('=')[1])
   free=os.statvfs(P).f_bavail*os.statvfs(P).f_frsize
   print('GUARD',mem,'kB',some,full,'free GiB',free//1024**3,flush=True)
   if free<50*1024**3 or mem<512*1024 or full>10 or (some>20 and mem<1024*1024):ret=125;break
   time.sleep(5)
  if p.poll() is not None:ret=p.returncode
 finally:
  if p.poll() is None:
   p.send_signal(signal.SIGINT)
   try:p.wait(timeout=12)
   except subprocess.TimeoutExpired:p.kill();p.wait()
  drain_children()
  assert not children()
  print('CHILD_SCOPE_EMPTY',flush=True)
print('RESULT',ret,'log',log,flush=True)
print('\n'.join(log.read_text(errors='replace').splitlines()[-35:]),flush=True)
fcntl.flock(lock,fcntl.LOCK_UN);os.close(lock)
sys.exit(ret)
