"""Execute the actual strict proper metadata gate natively with mocked SRAM."""
import ctypes as C
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('strict_prepare',ROOT/'tools/v851se-ram-diag/prepare_strict_proper.py')
P=importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)
B=Path('/data/workspace/v851se-boot-local-toolchain')

class MetadataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not P.DEST.is_dir():raise unittest.SkipTest('private strict source absent')
        cls.tmp=tempfile.TemporaryDirectory()
        board=(P.DEST/'board/sunxi/board.c').read_text()
        original=(P.SOURCE/'board/sunxi/board.c').read_text()
        if board!=P.patch_board(original):raise AssertionError('private board source differs from recipe')
        head=(P.DEST/'include/sunxi_image.h').read_text()
        struct=head[head.index('struct boot_file_head {'):head.index('/* Compile time check')]
        get=board[board.index('static struct boot_file_head * get_spl_header'):board.index('static const char *get_spl_dt_name')]
        get=get.replace('(void *)(ulong)0x40f00000','(void *)(ulong)SPL_ADDR')
        gate=board[board.index('int dram_init(void)'):board.index('\n#if defined(CONFIG_NAND_SUNXI)',board.index('int dram_init(void)'))]
        arch=(P.DEST/'arch/arm/mach-sunxi/board.c').read_text()
        if arch!=P.patch_arch((P.SOURCE/'arch/arm/mach-sunxi/board.c').read_text()):
            raise AssertionError('private architecture source differs from recipe')
        a=arch.index('if (gd->ram_size != (64UL << 20))')
        b=arch.index('\n\tdebug("Returning to FEL',a)
        publisher=arch[a:b].replace('(void *)0x40f00000','(void *)&header')
        c='''#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
typedef unsigned long ulong;
#define SPL_SIGNATURE "SPL"
#define SPL_DRAM_HEADER_VERSION 3
#define INVALID_SPL_HEADER ((void *)~0UL)
#define BOOT_DEVICE_BOARD 7
'''+struct+'''
static struct boot_file_head header;
#define SPL_ADDR ((uintptr_t)&header)
static struct { unsigned long ram_size; } global_data;
#define gd (&global_data)
static int boot_device;
#define SPL_DRAM_HEADER_VERSION 3
static void flush_dcache_range(unsigned long start, unsigned long end) {
    (void)start; (void)end;
}
static int publish(void) {
'''+publisher+'''
    return 0;
}

static int sunxi_get_boot_device(void) { return boot_device; }
'''+get+gate+'''
int test_publish(unsigned size, unsigned long *out) {
    memset(&header,0xa5,sizeof(header));
    gd->ram_size=(unsigned long)size << 20;
    int rc=publish();
    if (rc) return rc;
    boot_device=BOOT_DEVICE_BOARD;
    gd->ram_size=0;
    rc=dram_init();
    *out=gd->ram_size;
    return rc;
}
int test_replay(unsigned long *out) {
    gd->ram_size=0;
    int rc=dram_init();
    *out=gd->ram_size;
    return rc;
}
int test_gate(unsigned ver, unsigned size, unsigned script, unsigned env,
              unsigned valid, unsigned fel, unsigned long *out) {
    memset(&header,0,sizeof(header));
    memcpy(header.magic,"CPRAMv01",8);
    memcpy(header.spl_signature,valid?"SPL":"BAD",3);
    header.spl_signature[3]=ver;
    header.dram_size=size;
    header.fel_script_address=script;
    header.fel_uEnv_length=env;
    boot_device=fel?BOOT_DEVICE_BOARD:0;
    gd->ram_size=0;
    int rc=dram_init();
    *out=gd->ram_size;
    return rc;
}
'''
        path=Path(cls.tmp.name)
        (path/'gate.c').write_text(c)
        env=dict(os.environ,PATH=str(B/'bin')+':'+str(B/'extract/usr/bin')+':'+os.environ.get('PATH',''),
                 LD_LIBRARY_PATH=str(B/'extract/usr/lib/x86_64-linux-gnu'))
        subprocess.run([str(B/'bin/cc'),'-shared','-fPIC','-O2',str(path/'gate.c'),'-o',str(path/'gate.so')],
                       check=True,env=env,capture_output=True,timeout=25)
        cls.lib=C.CDLL(str(path/'gate.so'))
        cls.lib.test_gate.argtypes=[C.c_uint]*6+[C.POINTER(C.c_ulong)]
        cls.lib.test_gate.restype=C.c_int
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def gate(self,ver=3,size=64,script=0,env=0,valid=1,fel=1):
        out=C.c_ulong()
        rc=self.lib.test_gate(ver,size,script,env,valid,fel,C.byref(out))
        return rc,out.value
    def test_actual_publisher_and_consumer_pair(self):
        self.lib.test_publish.argtypes=[C.c_uint,C.POINTER(C.c_ulong)]
        self.lib.test_publish.restype=C.c_int
        for size in (0,32,128):
            out=C.c_ulong()
            self.assertEqual(self.lib.test_publish(size,C.byref(out)),-22)
        out=C.c_ulong()
        self.assertEqual(self.lib.test_publish(64,C.byref(out)),0)
        self.assertEqual(out.value,64<<20)
    def test_consumed_record_cannot_be_replayed(self):
        self.assertEqual(self.gate(),(0,64<<20))
        fn=self.lib.test_replay
        fn.argtypes=[C.POINTER(C.c_ulong)]
        fn.restype=C.c_int
        out=C.c_ulong()
        self.assertEqual(fn(C.byref(out)),-22)
        self.assertEqual(out.value,0)
    def test_valid_metadata_sets_exact_64m(self):
        self.assertEqual(self.gate(),(0,64<<20))
    def test_bad_signature_or_version(self):
        for kwargs in ({'valid':0},{'ver':2}):
            self.assertEqual(self.gate(**kwargs),(-22,0))
    def test_smaller_larger_or_overflowing_memory(self):
        for n in (0,32,63,65,128,0xffffffff):
            self.assertEqual(self.gate(size=n),(-22,0))
    def test_no_host_environment_or_non_fel_context(self):
        for kwargs in ({'script':1},{'env':1},{'script':0xffffffff,'env':0xffffffff},{'fel':0}):
            self.assertEqual(self.gate(**kwargs),(-22,0))

if __name__=='__main__':unittest.main()
