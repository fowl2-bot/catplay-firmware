"""Compare 32-bit ARM relocatable module contents despite debug stripping.

No linker or third-party dependency. Preserve the complete loadable section
payloads and the *meaning* of relocations targeting them; ignore debug-only
sections, section ordering and symbol table index renumbering. Fail closed on
malformed or unsupported ELF input. Never export ELF bytes or section names.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import struct

SHF_ALLOC = 2
SHT_NOBITS = 8
SHT_REL = 9
SHT_RELA = 4
SHT_SYMTAB = 2
ELF_HDR = struct.Struct("<16sHHIIIIIHHHHHH")
SHDR = struct.Struct("<IIIIIIIIII")
SYMENT = struct.Struct("<IIIBBH")
RELOC = struct.Struct("<II")
RELOCA = struct.Struct("<IIi")


class ElfSectionError(ValueError):
    pass


def allocated_fingerprint(path: Path) -> tuple:
    """Return sortable nonsecret canonical loadable section and relocation tuples."""
    data = path.read_bytes()
    if len(data) < ELF_HDR.size or len(data) > 128 * 1024 * 1024:
        raise ElfSectionError("ELF module absent, too short or unexpectedly large")
    (ident, etype, machine, version, _, _, shoff, flags, ehsize, _, _,
     shentsize, shnum, shstrndx) = ELF_HDR.unpack_from(data)
    if (ident[:7] != b"\x7fELF\x01\x01\x01" or etype != 1 or machine != 40
            or version != 1 or ehsize != ELF_HDR.size):
        raise ElfSectionError("expected ELF32 little-endian ARM relocatable")
    if not 1 <= shnum <= 4096 or shentsize != SHDR.size or shstrndx >= shnum:
        raise ElfSectionError("unsupported ELF32 section table layout")
    if shoff > len(data) or shnum * SHDR.size > len(data) - shoff:
        raise ElfSectionError("ELF32 section table outside file")
    sections = [SHDR.unpack_from(data, shoff + i * SHDR.size) for i in range(shnum)]

    def section_bytes(index: int) -> bytes:
        if index >= shnum:
            raise ElfSectionError("section index outside ELF table")
        sec = sections[index]
        if sec[1] == SHT_NOBITS:
            return b""
        offset, length = sec[4], sec[5]
        if offset > len(data) or length > len(data) - offset:
            raise ElfSectionError("section payload outside ELF file")
        return data[offset:offset + length]

    def name_at(table: bytes, offset: int) -> str:
        if offset >= len(table):
            raise ElfSectionError("string offset outside string table")
        end = table.find(b"\x00", offset)
        if end < 0:
            raise ElfSectionError("unterminated ELF string")
        try:
            return table[offset:end].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ElfSectionError("invalid ELF section or symbol name") from exc

    names_table = section_bytes(shstrndx)
    names = [name_at(names_table, sec[0]) for sec in sections]
    allocated = []
    for i, sec in enumerate(sections):
        if not (sec[2] & SHF_ALLOC):
            continue
        # Allocated SHT_NOBITS (BSS) contributes size/alignment/type, but
        # has no file content. Other allocated sections must compare bytes.
        payload = section_bytes(i)
        digest = hashlib.sha256(payload).hexdigest() if sec[1] != SHT_NOBITS else None
        allocated.append((names[i], sec[1], sec[2], sec[5], sec[8], digest))
    if not allocated:
        raise ElfSectionError("module has no allocated sections")

    def symbol_identity(symidx: int, symtabidx: int) -> tuple:
        if symtabidx >= shnum or sections[symtabidx][1] != SHT_SYMTAB:
            raise ElfSectionError("loadable relocation references missing symbol table")
        symtab = sections[symtabidx]
        payload = section_bytes(symtabidx)
        if symtab[9] != SYMENT.size or len(payload) % SYMENT.size:
            raise ElfSectionError("malformed ELF32 symbol table")
        if symidx >= len(payload) // SYMENT.size:
            raise ElfSectionError("relocation symbol index out of range")
        st_name, st_value, st_size, st_info, st_other, st_shndx = SYMENT.unpack_from(
            payload, symidx * SYMENT.size
        )
        strtab = section_bytes(symtab[6])
        name = name_at(strtab, st_name)
        if st_shndx == 0:
            owner = "UND"
        elif st_shndx == 0xFFF1:
            owner = "ABS"
        elif st_shndx == 0xFFF2:
            owner = "COM"
        elif st_shndx < shnum:
            owner = names[st_shndx]
        else:
            raise ElfSectionError("unsupported symbol section index")
        return name, owner, st_value, st_size, st_info, st_other

    relocations = []
    for i, sec in enumerate(sections):
        if sec[1] not in (SHT_REL, SHT_RELA):
            continue
        target = sec[7]
        if target >= shnum:
            raise ElfSectionError("relocation target section out of range")
        if not sections[target][2] & SHF_ALLOC:
            continue  # Ignore debug-only relocation sections.
        entry = RELOC if sec[1] == SHT_REL else RELOCA
        if sec[9] != entry.size:
            raise ElfSectionError("unexpected ARM relocation entry size")
        payload = section_bytes(i)
        if len(payload) % entry.size:
            raise ElfSectionError("truncated relocation section")
        for offset in range(0, len(payload), entry.size):
            item = entry.unpack_from(payload, offset)
            r_offset, r_info = item[:2]
            r_type, symidx = r_info & 0xFF, r_info >> 8
            if r_offset >= sections[target][5]:
                raise ElfSectionError("relocation offset outside target section")
            relocations.append((names[target], r_offset, r_type,
                                symbol_identity(symidx, sec[6]), sec[1],
                                item[2] if len(item) > 2 else 0))
    return tuple(sorted(allocated)), tuple(sorted(relocations))
