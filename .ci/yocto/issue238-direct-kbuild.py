from pathlib import Path
import fcntl,os,subprocess,sys,signal,hashlib
W=Path('/data/workspace/v851se-integration-20261121-reviewed');K=Path('/data/workspace/v851se-kernel-target-trial-20261120');P=W/'build/issue238-private';B=W/'build/issue87-private/kernel';S=K/'build/tmp/work-shared/v851se-yunlian/kernel-source';A=P/'aic-kbuild-src/src/SDIO/driver_fw/driver/aic8800';T=K/'build/tmp/work/v851se_yunlian-oe-linux-musleabi/linux-sunxi/7.2.13+git/recipe-sysroot-native/usr/bin';sys.path.insert(0,str(W/'.ci/yocto'));from private_child_scope import become_subreaper,drain_children
become_subreaper();env=os.environ.copy();env.update(PATH=f'{T}:{K}/bin:'+env.get('PATH',''),LD_LIBRARY_PATH=f'/data/workspace/v851se-boot-local-toolchain/extract/usr/lib/x86_64-linux-gnu:{K}/tools/host/usr/lib/x86_64-linux-gnu')
for n,h in [('.config','10f39d0d1d1c16775042d23fab2960338ec3b7599bd9493498532d96c12baa10'),('Module.symvers','4b2ca735531767419dde992fdae3b70866e67734c7263a5f2d1b8e90bc0a9a48')]:assert hashlib.sha256((B/n).read_bytes()).hexdigest()==h
with open(K/'locks/kernel-bitbake.lock','rb') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 log=P/'direct-kbuild.log';cmd=[str(K/'bin/make'),'-j1','-C',str(B),'M='+str(A),'O='+str(B),'ARCH=arm','LLVM=1','LLVM_IAS=1','LOCALVERSION=','CC='+str(T/'clang'),'LD='+str(T/'ld.lld'),'AR='+str(T/'llvm-ar'),'OBJCOPY='+str(T/'llvm-objcopy'),'STRIP='+str(T/'llvm-strip'),'modules'];print('DIRECT KBUILD START',flush=True)
 with log.open('w') as f:
  p=subprocess.Popen(cmd,env=env,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
  try:rc=p.wait(timeout=120)
  except subprocess.TimeoutExpired:
   p.send_signal(signal.SIGTERM)
   try:p.wait(timeout=8)
   except subprocess.TimeoutExpired:p.kill();p.wait()
   rc=124
  finally:drain_children()
 print('DIRECT KBUILD RESULT',rc,flush=True);print('\n'.join(log.read_text(errors='replace').splitlines()[-30:]),flush=True)
sys.exit(rc)
