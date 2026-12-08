"""Canonical synthetic input for #850; no device access."""
from hashlib import sha256
from pathlib import Path

FIXTURES = {"smoke": (320, 240, 8, 10), "colour": (800, 480, 60, 30)}


def marker(name, i):
    return (24*i, 24, 80) if name == "smoke" else ((12*i) % 768, 32, 160)


def luma(rgb):
    return 16 + (219*rgb + 127)//255


def frames(name):
    w, h, n, _ = FIXTURES[name]
    cw, ch = w//2, h//2
    if name == "smoke":
        base = [bytes(luma(24+24*(x//40)+8*(y//80)) for x in range(w))
                for y in range(h)]
        u = v = bytes([128])*(cw*ch)
    else:
        base = [bytes(luma(32+20*(x//100)+8*(y//120)) for x in range(w))
                for y in range(h)]
        u = bytes(80+48*((x//40+y//40)%3) for y in range(ch) for x in range(cw))
        v = bytes(176-48*((x//40+2*(y//40))%3) for y in range(ch) for x in range(cw))
    for i in range(n):
        x, mw, mh = marker(name, i)
        bar = bytes([luma(240)])*mw
        yield b"".join(row[:x]+bar+row[x+mw:] if y < mh else row
                       for y, row in enumerate(base)), u, v


def packed(planes, fmt):
    y, u, v = planes
    if fmt == "yuv420p":
        return y+u+v
    if fmt != "nv12":
        raise ValueError("unsupported input format")
    uv = bytearray(2*len(u))
    uv[::2], uv[1::2] = u, v
    return y+uv


def digest(name, fmt="yuv420p"):
    h = sha256()
    for planes in frames(name):
        h.update(packed(planes, fmt))
    return h.hexdigest()


def write(name, fmt, path: Path):
    with path.open("xb") as out:
        for planes in frames(name):
            out.write(packed(planes, fmt))
