"""Generate true little-endian ELF32 ARM relocatable fixtures, no compiler."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from elf32_allocated_sections import (
    ELF_HDR, RELOC, SHDR, SYMENT, ElfSectionError, allocated_fingerprint,
)


def make_elf(*, text: bytes = b"\x11\x22\x33\x44", debug: bytes | None = b"debug-symbols",
             symbol: str = "external_func", reloc_offset: int = 0,
             header_corrupt: bool = False, malformed_symbol: bool = False) -> bytes:
    assert len(text) >= 4
    strtab = ("\x00" + symbol + "\x00").encode()
    syms = SYMENT.pack(0, 0, 0, 0, 0, 0) + SYMENT.pack(1, 0, 0, 0x10, 0, 0)
    if malformed_symbol:
        syms = syms[:8]
    rel = RELOC.pack(reloc_offset, (1 << 8) | 2)
    payloads = [(".text", 1, 0x6, text, 0, 0, 0),
                (".strtab", 3, 0, strtab, 0, 0, 0),
                (".symtab", 2, 0, syms, 2 if debug is None else 3, 0, SYMENT.size),
                (".rel.text", 9, 0, rel, 3 if debug is None else 4, 1, RELOC.size)]
    if debug is not None:
        payloads.insert(1, (".debug_info", 1, 0, debug, 0, 0, 0))
    names = ["", *(p[0] for p in payloads), ".shstrtab"]
    names_table = b"\x00"
    name_offsets = {"": 0}
    for name in names[1:]:
        name_offsets[name] = len(names_table)
        names_table += name.encode() + b"\x00"
    payloads.append((".shstrtab", 3, 0, names_table, 0, 0, 0))
    out = bytearray(b"\x00" * ELF_HDR.size)
    hdrs = [SHDR.pack(0, 0, 0, 0, 0, 0, 0, 0, 0, 0)]
    for name, sh_type, sh_flags, buf, sh_link, sh_info, sh_entsize in payloads:
        while len(out) % 4:
            out.append(0)
        start = len(out)
        out.extend(buf)
        hdrs.append(SHDR.pack(name_offsets[name], sh_type, sh_flags, 0, start,
                              len(buf), sh_link, sh_info, 4, sh_entsize))
    while len(out) % 4:
        out.append(0)
    shoff = len(out)
    for hdr in hdrs:
        out.extend(hdr)
    ident = b"\x7fELF\x01\x01\x01" + b"\x00" * 9
    header = ELF_HDR.pack(ident, 1, 40 if not header_corrupt else 62, 1,
                          0, 0, shoff, 0, ELF_HDR.size, 0, 0,
                          SHDR.size, len(hdrs), len(hdrs)-1)
    out[:ELF_HDR.size] = header
    return bytes(out)


class Elf32AllocatedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "aic8800_fdrv.ko"

    def fp(self, **kwargs):
        self.path.write_bytes(make_elf(**kwargs))
        return allocated_fingerprint(self.path)

    def test_debug_only_stripping_preserves_loadable_code_and_relocations(self):
        original = self.fp(debug=b"private DWARF 123")
        stripped = self.fp(debug=None)
        self.assertEqual(original, stripped)
        self.assertEqual(1, len(stripped[0]))
        self.assertEqual(1, len(stripped[1]))

    def test_debug_byte_changes_are_ignored(self):
        self.assertEqual(self.fp(debug=b"first"), self.fp(debug=b"changed"))

    def test_changed_runtime_text_rejected_even_if_vermagic_would_match(self):
        self.assertNotEqual(self.fp(), self.fp(text=b"\xde\xad\xbe\xef"))

    def test_changed_relocation_symbol_rejected(self):
        self.assertNotEqual(self.fp(), self.fp(symbol="other_func"))

    def test_changed_relocation_offset_rejected(self):
        self.assertNotEqual(self.fp(), self.fp(reloc_offset=1))

    def test_invalid_machine_rejected(self):
        with self.assertRaisesRegex(ElfSectionError, "expected ELF32"):
            self.fp(header_corrupt=True)

    def test_truncated_elf_rejected(self):
        self.path.write_bytes(make_elf()[:-7])
        with self.assertRaisesRegex(ElfSectionError, "outside file"):
            allocated_fingerprint(self.path)

    def test_broken_symbol_table_rejected(self):
        with self.assertRaisesRegex(ElfSectionError, "malformed ELF32 symbol table"):
            self.fp(malformed_symbol=True)

    def test_out_of_bounds_relocation_rejected(self):
        with self.assertRaisesRegex(ElfSectionError, "relocation offset outside"):
            self.fp(reloc_offset=4)


if __name__ == '__main__':
    unittest.main()


@unittest.skipUnless(__import__('os').environ.get('ARM_GNU_TOOLCHAIN_BIN'),
                     'optional extracted GNU ARM binutils not provided')
class RealGnuArmRelocatableTests(unittest.TestCase):
    """Validate the fingerprint against *real ARM objects*, not a kernel ABI."""

    def setUp(self):
        import os
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        bindir = Path(os.environ['ARM_GNU_TOOLCHAIN_BIN'])
        self.assembler = bindir / 'arm-linux-gnueabihf-as'
        self.objcopy = bindir / 'arm-linux-gnueabihf-objcopy'
        self.assertTrue(self.assembler.is_file() and self.objcopy.is_file())

    def compile(self, *, symbol='external_func', text='    bl {symbol}\n    bx lr'):
        import subprocess
        source = self.root / 'source.s'
        source.write_text(
            '.syntax unified\n'
            '.section .text,"ax",%progbits\n'
            '.global helper\n'
            '.type helper,%function\n'
            'helper:\n'
            + text.format(symbol=symbol)
            + '\n.size helper, .-helper\n'
            '.section .data,"aw",%progbits\n'
            '.word 0x12345678\n'
        )
        output = self.root / 'object.o'
        subprocess.run([str(self.assembler), '-g', '-o', str(output), str(source)],
                       check=True, capture_output=True, text=True)
        return allocated_fingerprint(output)

    def test_real_arm_objcopy_strip_debug_preserves_allocations(self):
        import subprocess
        original = self.compile()
        path = self.root / 'object.o'
        stripped = self.root / 'stripped.o'
        subprocess.run([str(self.objcopy), '--strip-debug', str(path), str(stripped)],
                       check=True, capture_output=True, text=True)
        self.assertNotEqual(path.read_bytes(), stripped.read_bytes())
        self.assertEqual(original, allocated_fingerprint(stripped))
        self.assertEqual(2, len(original[1]))

    def test_real_arm_external_relocation_symbol_change_detected(self):
        original = self.compile(symbol='external_func')
        altered = self.compile(symbol='different_external')
        self.assertNotEqual(original, altered)

    def test_real_arm_code_change_detected(self):
        original = self.compile(text='    bl {symbol}\n    bx lr')
        altered = self.compile(text='    mov r0, #1\n    bl {symbol}\n    bx lr')
        self.assertNotEqual(original, altered)
