#!/usr/bin/env python3
"""Host-only encoder picture-geometry matrix for the E230 Cedrus driver.

No kernel build, device or decoder is used. The raw-format formulas are
pinned against the actual cedrus patch, re-evaluated for the documented
dashboard resolutions and both picture formats, and cross-checked against
the independent DMA budget model. The final section tests whether the
documented 256-byte ISP fetch-granule hypothesis stays consistent with the
live results recorded in E230-RGBA-TAIL.md; it does not claim the granule
is a register specification.
"""
import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
PATCH = next((ROOT / "meta-sunxi").rglob("0003-media-cedrus-add-v2-h264-encoder.patch"))
BUDGET = ROOT / "tools/cedrus-budget/budget.py"
PAGE = 4096
GRANULE = 256

# Negotiated dimensions must be 16-pixel multiples (cedrus_enc_h264_frmsize).
# 1920x1088 is the coded geometry for a 1080p dashboard, not 1080 crop.
DASHBOARD = [
    (320, 240, "baseline"),
    (400, 480, "region"),
    (640, 720, "half-720p"),
    (800, 480, "dashboard"),
    (1024, 608, "1024x600 panel"),
    (1280, 720, "720p"),
    (1280, 800, "1280x800"),
    (1920, 1088, "1080p coded"),
]

# Recorded live outcomes from E230-RGBA-TAIL.md (guard matrix and CREATE_BUFS
# matrix): stride, extra tail requested past the logical image, and whether the
# engine faulted on a zero-tail mapping.
LIVE = [
    ("p6 800x480 stride 3200 tail 0", 800, 480, 3200, 0, True),
    ("p0 800x480 stride 3200 tail 4096", 800, 480, 3200, 4096, False),
    ("p1 800x480 stride 3264 tail 0", 800, 480, 3264, 0, False),
    ("p2 800x496 stride 3264 tail 0", 800, 496, 3264, 0, False),
    ("p3 800x464 stride 3264 tail 0", 800, 464, 3264, 0, False),
    ("p4 320x240 stride 1280 tail 4096", 320, 240, 1280, 4096, False),
    ("p5 320x240 stride 1280 tail 0", 320, 240, 1280, 0, False),
]


def align(value, alignment):
    return (value + alignment - 1) // alignment * alignment


def page_slack(size):
    return align(size, PAGE) - size


def resulting_source(patch):
    """Approximate a patched file by keeping context and added lines."""
    lines = []
    for line in patch.splitlines():
        if line.startswith(("+++", "---")):
            continue
        if line.startswith(("+", " ")):
            lines.append(line[1:])
    return "\n".join(lines)


def pin_source(text):
    """Fail closed if the format/geometry code this model mirrors changed."""
    normalized = " ".join(text.split())
    snippets = [
        "min_bytesperline = width; if (pix_format->pixelformat == "
        "V4L2_PIX_FMT_RGBA32) min_bytesperline *= 4;",
        "bytesperline = ALIGN(bytesperline, pix_format->pixelformat == "
        "V4L2_PIX_FMT_RGBA32 ? 64 : 16);",
        "sizeimage += bytesperline * height / 2;",
        "case V4L2_PIX_FMT_RGBA32: if (check_mul_overflow(bytesperline, "
        "height, &sizeimage)) return -EINVAL;",
        "width_mbs = DIV_ROUND_UP(pix_format->width, 8);",
        "height_mbs = DIV_ROUND_UP(pix_format->height, 8);",
        "stride_mbs = pix_format->bytesperline / (rgba ? 64 : 16);",
        "rgba ? stride_mbs : stride_mbs * 2",
    ]
    missing = [snippet for snippet in snippets if snippet not in normalized]
    if missing:
        raise AssertionError(
            f"{PATCH}: pinned encoder geometry source changed; update this "
            f"model. Missing: {missing}")


def raw_geometry(width, height, rgba):
    """Mirror cedrus_enc_format_raw_prepare for the E230 picture queues."""
    minimum = width * (4 if rgba else 1)
    stride = align(minimum, 64 if rgba else 16)
    if rgba:
        size = stride * height
    else:
        size = stride * height + stride * height // 2
    return stride, size


def isp_geometry(width, height, stride, rgba):
    """Mirror the E230 ISP picture-info and stride programming."""
    width_mbs = (width + 7) // 8
    height_mbs = (height + 7) // 8
    stride_mbs = stride // (64 if rgba else 16)
    csi_stride_1 = stride_mbs if rgba else stride_mbs * 2
    return width_mbs, height_mbs, stride_mbs, csi_stride_1


def overread_hazard(stride, logical, mapped):
    """256-byte row-granule hypothesis: only a zero-tail mapping is exposed.

    If a fetched row is rounded up to the next 256-byte granule, a row that is
    already 256-aligned cannot overread; a non-aligned row overreads into the
    next row, except for the last row, which leaves the mapping. A mapped tail
    of at least one granule absorbs that last-row read. This is the model
    derived in E230-RGBA-TAIL.md, not a documented hardware bound.
    """
    return mapped == logical and stride % GRANULE != 0


def load_budget():
    spec = importlib.util.spec_from_file_location("cedrus_budget", BUDGET)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def check_matrix(budget):
    failures = []
    rows = []
    for width, height, label in DASHBOARD:
        for rgba in (False, True):
            fmt = "RGBA" if rgba else "NV12"
            stride, size = raw_geometry(width, height, rgba)
            minimum = width * (4 if rgba else 1)
            if stride != align(minimum, 64 if rgba else 16):
                failures.append(f"{label} {fmt}: unexpected stride {stride}")
            if stride < minimum or stride % (64 if rgba else 16):
                failures.append(f"{label} {fmt}: invalid stride {stride}")
            if budget.picture_stride(width, rgba) != stride:
                failures.append(f"{label} {fmt}: budget stride disagrees")
            if budget.surface(width, height, rgba) != align(size, PAGE):
                failures.append(
                    f"{label} {fmt}: budget surface "
                    f"{budget.surface(width, height, rgba)} != page-aligned "
                    f"driver sizeimage {align(size, PAGE)}")
            width_mbs, height_mbs, stride_mbs, csi = isp_geometry(
                width, height, stride, rgba)
            if width_mbs * 8 < width or width_mbs * 8 - width >= 8:
                failures.append(f"{label} {fmt}: ISP width unit mismatch")
            if height_mbs * 8 < height or height_mbs * 8 - height >= 8:
                failures.append(f"{label} {fmt}: ISP height unit mismatch")
            if csi * (2 if rgba else 1) < width_mbs:
                failures.append(
                    f"{label} {fmt}: CSI stride {csi} cannot cover "
                    f"ISP width {width_mbs}")
            mapped = align(size, PAGE)
            rows.append((label, width, height, fmt, stride, size,
                         page_slack(size),
                         "risk" if overread_hazard(stride, size, mapped) else "safe"))
    if failures:
        raise AssertionError("\n".join(failures))
    return rows


def check_live():
    failures = []
    for label, width, height, stride, tail, faulted in LIVE:
        logical = stride * height
        mapped = align(logical + tail, PAGE)
        predicted = overread_hazard(stride, logical, mapped)
        if predicted != faulted:
            failures.append(
                f"{label}: hypothesis predicts "
                f"{'fault' if predicted else 'success'}, recorded "
                f"{'fault' if faulted else 'success'}")
    if failures:
        raise AssertionError("\n".join(failures))


def check_model():
    """Guard the model itself against silent arithmetic drift."""
    assert raw_geometry(800, 480, False) == (800, 576000)
    assert raw_geometry(800, 480, True) == (3200, 1536000)
    assert raw_geometry(320, 240, True) == (1280, 307200)
    assert isp_geometry(800, 480, 3200, True) == (100, 60, 50, 50)
    assert isp_geometry(800, 480, 800, False) == (100, 60, 50, 100)
    try:
        pin_source(resulting_source(PATCH.read_text()).replace(
            "min_bytesperline *= 4;", ""))
    except AssertionError:
        pass
    else:
        raise AssertionError("source pinning accepted a mutated patch")


def report(rows):
    print(f"source: {PATCH.relative_to(ROOT)}")
    print(f"{'case':14s} {'geometry':>12s} {'fmt':4s} {'stride':>6s} "
          f"{'sizeimage':>9s} {'slack':>5s} {'H256':>4s}")
    for label, width, height, fmt, stride, size, slack, risk in rows:
        print(f"{label:14s} {width:4d}x{height:<7d} {fmt:4s} {stride:6d} "
              f"{size:9d} {slack:5d} {risk:>4s}")
    risky = [row for row in rows if row[7] == "risk"]
    print("H256 risk rows (hypothesis, not a hardware bound): "
          + (", ".join(f"{r[0]} {r[3]}" for r in risky) if risky else "none"))


def main():
    pin_source(resulting_source(PATCH.read_text()))
    check_model()
    budget = load_budget()
    rows = check_matrix(budget)
    check_live()
    report(rows)
    print(f"PASS encoder geometry: {len(rows)} format/resolution cases, "
          f"{len(LIVE)} recorded live outcomes consistent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
