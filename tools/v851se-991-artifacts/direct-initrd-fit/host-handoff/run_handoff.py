#!/usr/bin/env python3
"""Out-of-tree host check: verbatim U-Boot boot_ramdisk_high + fdt_initrd run against the exact rev/5 fit.itb.
LMB is a C shim (not lib/lmb.c). Host only; no device access."""
import ctypes as C, hashlib, json, re, struct, subprocess, sys
from pathlib import Path
T=Path('/data/workspace/v851se-boot-local-toolchain'); S=T/'build/v851-main/source'; LIB=T/'extract/usr/lib/x86_64-linux-gnu'
A=Path('/data/workspace/v851se-991-artifacts/direct-initrd-fit'); H=Path(__file__).parent
PIN={'boot/image-board.c':'47e07ccef3eca419d4deac8b125ca1038cb6df109246b8ee01c0a2c55228f62a','boot/fdt_support.c':'5464031d729647c1fa2028f8a9464bbdffe4318f2b7653cc1fcc5f74e3555bc7'}
sha=lambda b:hashlib.sha256(b).hexdigest()
src={}
for r,d in PIN.items():
    b=(S/r).read_bytes(); assert sha(b)==d,'source drift '+r; src[r]=b.decode()
def extract(s,pat):
    m=re.search(pat,s,re.M); i=s.index('{',m.end()); n=1; p=i+1
    while n:
        n+= (s[p]=='{')-(s[p]=='}'); p+=1
    return s[m.start():p]
fs=src['boot/fdt_support.c']
fn=[extract(fs,r'^int fdt_find_or_add_subnode\('),extract(fs,r'^static inline int fdt_setprop_uxx\('),extract(fs,r'^int fdt_initrd\('),extract(src['boot/image-board.c'],r'^int boot_ramdisk_high\(')]
shim=r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <libfdt.h>
typedef unsigned long ulong; typedef unsigned long phys_addr_t; typedef unsigned long phys_size_t; typedef unsigned long long u64;
enum lmb_mem_type {LMB_MEM_ALLOC_ADDR,LMB_MEM_ALLOC_MAX,LMB_MEM_ALLOC_ANY};
#define LMB_NONE 0
#define CHUNKSZ 65536
#define CONFIG_MP 0
#define IS_ENABLED(x) (x)
#define ALIGN(n,a) (((n)+(a)-1)&~((a)-1))
#define ARCH_DMA_MINALIGN 64
#define BOOTSTAGE_ID_COPY_RAMDISK 0
#define debug(...) ((void)0)
#define puts(x) fputs(x,stderr)
static char *env_initrd_high; static int memmove_calls, alloc_calls; static ulong last_alloc_addr,last_alloc_len; static int last_type;
static ulong reserved[8][2]; static int nres;
static char *env_get(const char*k){return strcmp(k,"initrd_high")?NULL:env_initrd_high;}
static ulong hextoul(const char*s,char**e){ulong v=strtoul(s,e,16);return v==0xffffffffUL?~0UL:v;} /* emulate 32-bit ARM ulong: ~0UL==0xffffffff */
static phys_size_t env_get_bootm_mapsize(void){return 0x02000000;}
static phys_addr_t env_get_bootm_low(void){return 0x40000000;}
static void bootstage_mark(int x){}
static void flush_cache(ulong a,ulong b){}
static void memmove_wd(void*t,void*f,size_t l,ulong c){memmove_calls++;}
static int lmb_alloc_mem(enum lmb_mem_type t,ulong align,phys_addr_t*addr,ulong len,int fl){
  alloc_calls++; last_type=t; last_alloc_addr=*addr; last_alloc_len=len;
  if(t!=LMB_MEM_ALLOC_ADDR) return -1;
  for(int i=0;i<nres;i++) if(*addr<reserved[i][1] && *addr+len>reserved[i][0]) return -1;
  if(*addr<0x40000000||*addr+len>0x44000000) return -1;
  reserved[nres][0]=*addr; reserved[nres][1]=*addr+len; nres++; return 0;}
'''
body='\n\n'.join(fn)
wrap=r'''
void setup(const char*ih){env_initrd_high=(char*)ih;memmove_calls=alloc_calls=nres=0;}
void reserve(ulong a,ulong b){reserved[nres][0]=a;reserved[nres][1]=b;nres++;}
int run_rd(ulong d,ulong l,ulong*s,ulong*e,ulong*stats){int r=boot_ramdisk_high(d,l,s,e);stats[0]=memmove_calls;stats[1]=alloc_calls;stats[2]=last_type;stats[3]=last_alloc_addr;stats[4]=last_alloc_len;return r;}
int run_initrd(void*fdt,ulong s,ulong e){return fdt_initrd(fdt,s,e);}
'''
(H/'harness.c').write_text(shim+body+wrap)
subprocess.run([str(T/'bin/cc'),'-shared','-fPIC','-O1','-o',str(H/'harness.so'),str(H/'harness.c'),'-L'+str(LIB),'-Wl,-rpath,'+str(LIB),'-lfdt'],check=True)
L=C.CDLL(str(H/'harness.so')); 
L.setup.argtypes=[C.c_char_p]; L.reserve.argtypes=[C.c_ulong,C.c_ulong]; L.run_initrd.argtypes=[C.c_void_p,C.c_ulong,C.c_ulong]; lf=C.CDLL(str(LIB/'libfdt.so.1'))
fit=(A/'fit.itb').read_bytes(); assert sha(fit)=='11e2e4b46b83c67964347e24ddc6ff4e78fa9267bca720e6ffd1a5f1f3a74fac'
dts=subprocess.run([str(T/'bin/dtc'),'-I','dtb','-O','dts',str(A/'fit.itb')],capture_output=True,text=True,check=True).stdout
def node(n):
    b=re.search(r'\t\t'+n+r' \{\n(.*?)\n\t\t\};',dts,re.S).group(1)
    return {k:int(re.search(k+r' = <(0x[0-9a-f]+)>',b).group(1),16) for k in ('data-size','data-offset')}
tot=struct.unpack_from('>I',fit,4)[0]; base=0x41000000+((tot+3)&~3)
rd,fd,kn=node('ramdisk-1'),node('fdt-1'),node('kernel-1')
rd_addr=base+rd['data-offset']; rd_len=rd['data-size']
res={'fit_sha256':sha(fit),'ramdisk_addr':hex(rd_addr),'ramdisk_len':hex(rd_len)}
blob=fit[(base-0x41000000)+fd['data-offset']:][:fd['data-size']]
assert sha(blob)==sha((A/'derived.dtb').read_bytes()),'FIT fdt != derived.dtb'
assert sha(fit[(base-0x41000000)+rd['data-offset']:][:rd_len])==sha((A/'rootfs.erofs').read_bytes()),'FIT ramdisk != rootfs.erofs'
def rd_run(ih,pre):
    global KEEP; KEEP=C.create_string_buffer(ih.encode()); L.setup(C.cast(KEEP,C.c_char_p))
    for a,b in pre:L.reserve(a,b)
    s,e=C.c_ulong(),C.c_ulong(); st=(C.c_ulong*5)()
    r=L.run_rd(C.c_ulong(rd_addr),C.c_ulong(rd_len),C.byref(s),C.byref(e),st)
    return r,s.value,e.value,list(st)
# kernel region reserved first (bootm order), U-Boot top 20 MiB, handoff
pre=[(0x40008000,0x40008000+kn['data-size']),(0x40F00000,0x40F00080),(0x44000000-0x1400000,0x44000000)]
r,s,e,st=rd_run('ffffffff',pre)
res['inplace']={'rc':r,'start':hex(s),'end':hex(e),'memmove_calls':st[0],'lmb_calls':st[1],'lmb_type_ALLOC_ADDR':st[2]==0,'lmb_addr':hex(st[3])}
assert r==0 and s==rd_addr and e==rd_addr+rd_len and st[0]==0 and st[2]==0,res
# negative: initrd_high=41000000 must copy (memmove) and the shim, which allows only ALLOC_ADDR, must refuse
r2,*_=rd_run('41000000',pre); res['proper_env_41000000_rc_nonzero_copy_path']=(r2!=0)
# conflicting reservation must fail the in-place alloc
r3,*_=rd_run('ffffffff',pre+[(rd_addr+0x1000,rd_addr+0x2000)]); res['in_place_conflict_rejected']=(r3!=0)
# fdt_initrd on a padded copy of the exact FIT FDT (as boot_relocate_fdt does, +0x3000 pad)
buf=C.create_string_buffer(len(blob)+0x3000); C.memmove(buf,blob,len(blob))
assert lf.fdt_open_into(buf,buf,len(blob)+0x3000)==0
KEEP2=C.create_string_buffer(b'ffffffff'); L.setup(C.cast(KEEP2,C.c_char_p)); rc=L.run_initrd(buf,C.c_ulong(s),C.c_ulong(e)); res['fdt_initrd_rc']=rc
out=bytes(buf.raw); open(H/'fdt-after-initrd.dtb','wb').write(out[:struct.unpack_from('>I',out,4)[0]])
print('rc',rc,len(out),file=sys.stderr)
txt=subprocess.run([str(T/'bin/dtc'),'-I','dtb','-O','dts',str(H/'fdt-after-initrd.dtb')],capture_output=True,text=True).stdout
lf.fdt_getprop.restype=C.c_void_p; lf.fdt_getprop.argtypes=[C.c_char_p,C.c_int,C.c_char_p,C.POINTER(C.c_int)]
fb=C.create_string_buffer(open(H/'fdt-after-initrd.dtb','rb').read())
co=lf.fdt_path_offset(fb,b'/chosen'); ln=C.c_int()
def prop(n):
    ptr=lf.fdt_getprop(fb,co,n,C.byref(ln)); return C.string_at(ptr,ln.value)
res['initrd_start_prop']='0x%x'%struct.unpack('>I',prop(b'linux,initrd-start'))[0]
res['initrd_end_prop']='0x%x'%struct.unpack('>I',prop(b'linux,initrd-end'))[0]
res['memreserve']=re.findall(r'/memreserve/\s+(\S+ \S+);',txt)
res['bootargs_after']=prop(b'bootargs').rstrip(b'\0').decode()
assert int(res['initrd_start_prop'],16)==rd_addr and int(res['initrd_end_prop'],16)==rd_addr+rd_len
assert 'root=/dev/initrd' in res['bootargs_after'] and rc==0
print(json.dumps(res,indent=1))
