#!/usr/bin/env python3
"""Offline capture-index diagnostic for Cedrus encoder captures.

Split one raw capture by the packet sizes recorded in the stress-harness
metrics, classify every packet, and aggregate the result per capture buffer
index as returned by DQBUF. This is a read-only host tool: no device, no
kernel build, no decoder and no repair of the stream.

A packet is intact when it starts with Annex B at offset zero, contains a
coded slice, and has no forbidden_zero_bit set. A damaged packet that does
not start with Annex B reports the length of its leading repeated 16-bit
word, which is the corruption shape seen on V851SE E230 captures.

Exit status: 0 every packet intact, 1 damage found, 2 malformed input.
"""
import argparse
import collections
import gzip
import json
import pathlib
import re
import sys

START = re.compile(rb"\x00\x00(?:\x00)?\x01")
SLICE_TYPES = (1, 5)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read_capture(path):
    path = pathlib.Path(path)
    data = path.read_bytes()
    if path.suffix == ".gz":
        data = gzip.decompress(data)
    require(data, f"{path}: empty capture")
    return data


def parse_metrics(path):
    """Return [(frame, bytes, flags, capture_index)] from harness metrics."""
    packets = []
    for line in pathlib.Path(path).read_text().splitlines():
        if not line.startswith("frame="):
            continue
        fields = dict(token.split("=", 1) for token in line.split() if "=" in token)
        require("bytes" in fields and "frame" in fields, f"incomplete row: {line}")
        require("capture_index" in fields,
                "metrics row has no capture_index; rerun the harness with "
                "buffer-index reporting enabled")
        packets.append((int(fields["frame"]), int(fields["bytes"]),
                        int(fields.get("flags", "0"), 0), int(fields["capture_index"])))
    require(packets, f"{path}: no frame rows")
    require([p[0] for p in packets] == list(range(len(packets))),
            "frame numbers are not contiguous from zero")
    return packets


def classify(packet):
    nals = [(m.start(), packet[m.end()] & 0x1f, packet[m.end()] & 0x80)
            for m in START.finditer(packet) if m.end() < len(packet)]
    starts = bool(nals) and nals[0][0] == 0
    forbidden = any(f for _, _, f in nals)
    has_slice = any(t in SLICE_TYPES for _, t, _ in nals)
    repeated = 0
    if not starts:
        while repeated + 2 <= len(packet) and packet[repeated:repeated + 2] == packet[:2]:
            repeated += 2
    return {
        "intact": starts and has_slice and not forbidden,
        "annexb_at_zero": starts,
        "nal_layout": [[offset, kind] for offset, kind, _ in nals],
        "forbidden_bit": forbidden,
        "repeat_prefix_bytes": repeated,
        "first_word": packet[:2].hex(),
    }


def summarize(capture, packets):
    require(sum(size for _, size, _, _ in packets) == len(capture),
            "packet sizes do not account for the capture exactly")
    indexes = collections.OrderedDict()
    pos = 0
    for frame, size, flags, index in packets:
        require(size > 0 and pos + size <= len(capture), f"frame {frame}: bad size {size}")
        result = classify(capture[pos:pos + size])
        pos += size
        entry = indexes.setdefault(index, {
            "packets": 0, "intact": 0, "damaged": 0,
            "repeat_prefix_bytes": set(), "first_words": set(),
            "nal_layouts": set(), "flags": set(),
        })
        entry["packets"] += 1
        entry["flags"].add(flags)
        if result["intact"]:
            entry["intact"] += 1
            entry["nal_layouts"].add(tuple((o, k) for o, k in result["nal_layout"]))
        else:
            entry["damaged"] += 1
            entry["repeat_prefix_bytes"].add(result["repeat_prefix_bytes"])
            entry["first_words"].add(result["first_word"])
    order = [p[3] for p in packets]
    distinct = len(indexes)
    period = next((p for p in range(distinct, len(order) + 1)
                   if all(order[i] == order[i % p] for i in range(len(order)))),
                  len(order))
    rotation = order[:period]
    for index, entry in indexes.items():
        entry["repeat_prefix_bytes"] = sorted(entry["repeat_prefix_bytes"])
        entry["first_words"] = sorted(entry["first_words"])
        entry["nal_layouts"] = [list(x) for x in sorted(entry["nal_layouts"])]
        entry["flags"] = [hex(x) for x in sorted(entry["flags"])]
    damaged = [i for i, e in indexes.items() if e["damaged"]]
    if not damaged:
        verdict = "clean"
    elif len(damaged) == len(indexes):
        verdict = "corruption across every capture index"
    elif len(damaged) == 1:
        verdict = f"buffer-index-specific corruption at capture index {damaged[0]}"
    else:
        verdict = f"corruption across capture indexes {damaged}"
    return {
        "capture_bytes": len(capture),
        "packets": len(packets),
        "capture_indexes": list(indexes),
        "rotation": {
            "order": order,
            "period": period,
            "cycle": rotation,
            "periodic": period == distinct,
        },
        "indexes": indexes,
        "damaged_indexes": damaged,
        "intact_indexes": [i for i in indexes if i not in damaged],
        "verdict": verdict,
    }


def render(summary, capture, metrics):
    lines = [f"capture={capture} metrics={metrics}",
             f"packets={summary['packets']} bytes={summary['capture_bytes']} "
             f"indexes={summary['capture_indexes']} "
             f"rotation_periodic={summary['rotation']['periodic']}"]
    for index, e in summary["indexes"].items():
        detail = ""
        if e["damaged"]:
            detail = (f" repeat_prefix_bytes={e['repeat_prefix_bytes']}"
                      f" first_words={e['first_words']}")
        lines.append(f"capture_index {index}: packets={e['packets']} "
                     f"intact={e['intact']} damaged={e['damaged']}"
                     f" nal_layouts={e['nal_layouts']}{detail}")
    lines.append(f"verdict: {summary['verdict']}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("capture", type=pathlib.Path)
    parser.add_argument("metrics", type=pathlib.Path)
    parser.add_argument("--json", action="store_true", help="emit the summary as JSON")
    args = parser.parse_args(argv)
    try:
        summary = summarize(read_capture(args.capture), parse_metrics(args.metrics))
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(render(summary, args.capture, args.metrics))
    return 0 if not summary["damaged_indexes"] else 1


if __name__ == "__main__":
    sys.exit(main())
