#!/usr/bin/env python3
"""Inspect retained ARM engine and resolve its DSO closure without execution."""
import hashlib
import pathlib
import re
import struct
import subprocess
import sys

binary, root, readelf = map(pathlib.Path, sys.argv[1:])
root = root.resolve()
seen = set()
queue = [binary]
needed = set()
while queue:
    path = queue.pop().resolve()
    if path in seen:
        continue
    seen.add(path)
    data = path.read_bytes()
    assert data[:7] == b'\x7fELF\x01\x01\x01', path
    header = struct.unpack_from('<HHIIIIIHHHHHH', data, 16)
    assert header[0] == 3 and header[1] == 40, path
    assert header[6] & 0xff000600 == 0x05000400, path
    if path == binary.resolve():
        segments = [struct.unpack_from('<IIIIIIII', data, header[4] + i * header[8]) for i in range(header[9])]
        assert any(s[0] == 3 and data[s[1]:s[1]+s[4]] == b'/lib/ld-musl-armhf.so.1\0' for s in segments)
        print('SHA256', hashlib.sha256(data).hexdigest(), 'file bytes', len(data))
        print('PT_LOAD bytes', sum(s[4] for s in segments if s[0] == 1), sum(s[5] for s in segments if s[0] == 1))
    dynamic = subprocess.check_output([str(readelf), '-d', str(path)], text=True)
    assert not re.search(r'\((RPATH|RUNPATH)\)', dynamic), path
    for name in re.findall(r'\(NEEDED\).*\[(.*?)\]', dynamic):
        assert pathlib.Path(name).name == name
        candidates = [d / name for d in (root / 'lib', root / 'usr/lib') if (d / name).is_file()]
        assert len(candidates) == 1 and candidates[0].resolve().is_relative_to(root), name
        queue.append(candidates[0])
        needed.add(name)
print('Resolved DSO closure:', ', '.join(sorted(needed)))
assert len(needed) == 12
