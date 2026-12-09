"""ELF header mapping regression for the raw eGON loading path."""
import struct
import unittest
from verify_fel_pair import spl_payload_start

class HeaderAlignedLoad(unittest.TestCase):
    def setUp(self):
        self.phys=0x20000
        self.entry=0x28060
        self.offset=self.entry-self.phys
        self.end=self.offset+16
        self.elf=bytearray(self.end+80)
        struct.pack_into('<I',self.elf,32,self.end)
        struct.pack_into('<HH',self.elf,46,40,2)
        self.elf[self.offset:self.end]=bytes(range(16))
        struct.pack_into('<10I',self.elf,self.end+40,
                         0,1,6,self.entry,self.offset,16,0,0,4,0)
        self.raw=bytearray(96)+self.elf[self.offset:self.end]

    def check(self, **overrides):
        args=dict(off=0,phys=self.phys,filesz=self.end,memsz=self.end,align=0x10000)
        args.update(overrides)
        return spl_payload_start(self.elf,self.raw,**args)

    def test_header_only_prefix(self):
        self.assertEqual(self.check(),self.entry)

    def test_payload_mismatch(self):
        self.raw[96]^=1
        with self.assertRaisesRegex(ValueError,'differ'):
            self.check()

    def test_allocated_prefix(self):
        struct.pack_into('<I',self.elf,self.end+40+12,self.phys)
        with self.assertRaisesRegex(ValueError,'allocated'):
            self.check()

    def test_bad_alignment_or_bss(self):
        for args in ({'align':0x20000},{'off':1},{'memsz':self.end+1}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.check(**args)

if __name__=='__main__':
    unittest.main()
