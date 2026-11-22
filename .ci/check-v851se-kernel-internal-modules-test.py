#!/usr/bin/env python3
"""Synthetic checks; never invoke a compiler or touch live devices."""
import importlib.util
from pathlib import Path
import struct
import unittest

p=Path(__file__).with_name('check-v851se-kernel-internal-modules.py')
spec=importlib.util.spec_from_file_location('v851se_internal_modules',p)
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)


def elf_module(release='7.2.13-c2a',arch=40,etype=1):
    b=bytearray(52)
    b[:6]=b'\x7fELF\x01\x01'
    struct.pack_into('<HH',b,16,etype,arch)
    return bytes(b)+f'vermagic={release} ARMv7 p2v8 '.encode()+b'\x00'


def sv(name,module='vmlinux'):
    return f'0x00000000\t{name}\t{module}\tEXPORT_SYMBOL_GPL\t\n'


class InternalModuleContractTests(unittest.TestCase):
    def test_valid_arm_elf_and_vermagic(self):
        self.assertEqual(mod.validate_arm_module(elf_module()),'7.2.13-c2a ARMv7 p2v8 ')

    def test_wrong_release_including_plus_fails(self):
        with self.assertRaisesRegex(mod.EvidenceError,'vermagic/release mismatch'):
            mod.validate_arm_module(elf_module('7.2.13-c2a+'))

    def test_wrong_architecture_fails(self):
        with self.assertRaisesRegex(mod.EvidenceError,'not ARM ET_REL'):
            mod.validate_arm_module(elf_module(arch=62))

    def test_not_relocatable_fails(self):
        with self.assertRaisesRegex(mod.EvidenceError,'not ARM ET_REL'):
            mod.validate_arm_module(elf_module(etype=2))

    def test_bad_elf_magic_fails(self):
        with self.assertRaisesRegex(mod.EvidenceError,'ELF32'):
            mod.validate_arm_module(b'no')

    def test_missing_or_duplicate_vermagic_fails(self):
        with self.assertRaisesRegex(mod.EvidenceError,'exactly one'):
            mod.validate_arm_module(elf_module()+b'vermagic=7.2.13-c2a ARMv7\x00')

    def test_symvers_includes_exact_14_new_modules(self):
        builtin=''.join(sv(f'kernel_{i}') for i in range(1001))
        additional=''.join(sv(name,module) for module,names in mod.REQUIRED_EXTRA_EXPORTS.items() for name in sorted(names))
        self.assertEqual(mod.validate_symbols(builtin.encode(),(builtin+additional).encode()),(1001,1015))

    def test_missing_in_tree_export_fails(self):
        builtin=''.join(sv(f'kernel_{i}') for i in range(1001))
        new=''.join(sv(name,module) for module,names in mod.REQUIRED_EXTRA_EXPORTS.items() for name in sorted(names) if name!='crc_ccitt')
        with self.assertRaisesRegex(mod.EvidenceError,'expected 14'):
            mod.validate_symbols(builtin.encode(),(builtin+new).encode())

    def test_dropped_builtin_export_fails(self):
        builtin=''.join(sv(f'kernel_{i}') for i in range(1001))
        newer=''.join(sv(f'kernel_{i}') for i in range(1000))
        with self.assertRaisesRegex(mod.EvidenceError,'missing or changed built-in'):
            mod.validate_symbols(builtin.encode(),newer.encode())

    def test_duplicate_symbol_fails(self):
        with self.assertRaisesRegex(mod.EvidenceError,'duplicate'):
            mod.parse_symvers((sv('foo')+sv('foo')).encode())

if __name__=='__main__':unittest.main()
