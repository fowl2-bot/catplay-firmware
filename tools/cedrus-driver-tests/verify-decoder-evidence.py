#!/usr/bin/env python3
"""Offline audit of the archived V851SE decoder reports and captures (#852).

No device, kernel build, ffmpeg, or libavcodec is required. Each archived
report is checked against its hash-pinned metrics, capture and manifest, and
each archived capture is independently checked for all-IDR Annex B packet
layout plus the SPS/PPS fields needed by a bounded stateless H264 decoder
fixture. Reports for 90-frame captures that were not archived are checked
only against their archived metrics and recorded hashes. This validates the
reports and fixture structure, not decoded pixel output.
"""
import argparse
import hashlib
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
EVIDENCE = HERE / "evidence"
START = re.compile(rb"\x00\x00(?:\x00)?\x01")
METRIC_ROW = re.compile(
    r"^frame=(\d+) latency_ms=(\d+) bytes=(\d+) flags=(0x[0-9a-f]+) capture_index=(\d+)$",
    re.M,
)
SUMMARY = re.compile(r"^frames=(\d+) encoded_bytes=(\d+)\b", re.M)
FORMAT_ROW = re.compile(
    r"^S_FMT type=2 width=(\d+) height=(\d+) fourcc=([0-9a-f]+) stride=(\d+) size=(\d+)$",
    re.M,
)
NEG_RC = -1094995529  # AVERROR_INVALIDDATA recorded by the archived decoder runs


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def verify_manifest(directory):
    """Check every SHA256SUMS entry and reject unlisted visible artifacts."""
    manifest_path = directory / "SHA256SUMS"
    lines = [line for line in manifest_path.read_text().splitlines() if line.strip()]
    require(lines, f"{directory}: empty SHA256SUMS")
    listed = {}
    for line in lines:
        fields = line.split(None, 1)
        require(len(fields) == 2 and re.fullmatch(r"[0-9a-f]{64}", fields[0]),
                f"{manifest_path}: malformed line {line!r}")
        name = fields[1].strip()
        path = pathlib.PurePosixPath(name)
        require(not path.is_absolute() and ".." not in path.parts,
                f"{manifest_path}: unsafe path {name!r}")
        require(name not in listed, f"{manifest_path}: duplicate path {name!r}")
        listed[name] = fields[0]
        file_path = directory / name
        require(file_path.is_file(), f"{manifest_path}: missing {name}")
        require(sha256(file_path.read_bytes()) == fields[0],
                f"{manifest_path}: hash mismatch for {name}")
    for path in directory.rglob("*"):
        if not path.is_file() or path.name.startswith(".") or path.name == "SHA256SUMS":
            continue
        name = path.relative_to(directory).as_posix()
        require(name in listed, f"{manifest_path}: unlisted file {name}")
    return len(listed)


class Bits:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def bit(self):
        require(self.pos < len(self.data) * 8, "SPS/PPS truncated")
        value = (self.data[self.pos >> 3] >> (7 - (self.pos & 7))) & 1
        self.pos += 1
        return value

    def bits(self, count):
        value = 0
        for _ in range(count):
            value = (value << 1) | self.bit()
        return value

    def ue(self):
        zeros = 0
        while self.bit() == 0:
            zeros += 1
            require(zeros <= 31, "Exp-Golomb prefix too long")
        return (1 << zeros) - 1 + (self.bits(zeros) if zeros else 0)

    def se(self):
        value = self.ue()
        return (value + 1) // 2 if value & 1 else -(value // 2)


def rbsp(nal):
    out = bytearray()
    i = 0
    while i < len(nal):
        if i + 2 < len(nal) and nal[i:i + 3] == b"\x00\x00\x03":
            out.extend(b"\x00\x00")
            i += 3
        else:
            out.append(nal[i])
            i += 1
    return bytes(out)


def parse_sps(nal):
    require((nal[0] & 31) == 7 and len(nal) > 1, "not an SPS NAL")
    bits = Bits(rbsp(nal[1:]))
    profile = bits.bits(8)
    bits.bits(8)  # constraint flags and reserved bits
    level = bits.bits(8)
    bits.ue()  # seq_parameter_set_id
    chroma_format_idc = 1
    separate_colour_plane = 0
    if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        chroma_format_idc = bits.ue()
        if chroma_format_idc == 3:
            separate_colour_plane = bits.bit()
        bits.ue()  # bit_depth_luma_minus8
        bits.ue()  # bit_depth_chroma_minus8
        bits.bit()  # qpprime_y_zero_transform_bypass_flag
        if bits.bit():  # seq_scaling_matrix_present_flag
            count = 12 if chroma_format_idc == 3 else 8
            for index in range(count):
                if bits.bit():
                    size = 16 if index < 6 else 64
                    last, nxt = 8, 8
                    for _ in range(size):
                        if nxt:
                            nxt = (last + bits.se() + 256) % 256
                        last = nxt if nxt else last
    log2_max_frame_num = bits.ue() + 4
    poc_type = bits.ue()
    if poc_type == 0:
        log2_max_poc_lsb = bits.ue() + 4
    elif poc_type == 1:
        bits.bit()
        bits.se()
        bits.se()
        for _ in range(bits.ue()):
            bits.se()
        log2_max_poc_lsb = None
    else:
        log2_max_poc_lsb = None
    max_num_ref_frames = bits.ue()
    bits.bit()  # gaps_in_frame_num_value_allowed_flag
    width_mbs = bits.ue() + 1
    height_map_units = bits.ue() + 1
    frame_mbs_only = bits.bit()
    if not frame_mbs_only:
        bits.bit()  # mb_adaptive_frame_field_flag
    direct_8x8_inference = bits.bit()
    crop_left = crop_right = crop_top = crop_bottom = 0
    if bits.bit():
        crop_left, crop_right, crop_top, crop_bottom = (bits.ue() for _ in range(4))
    width = width_mbs * 16
    height = (2 - frame_mbs_only) * height_map_units * 16
    if chroma_format_idc != 0 and not separate_colour_plane:
        sub_width_c = 2 if chroma_format_idc in (1, 2) else 1
        sub_height_c = 2 if chroma_format_idc == 1 else 1
        width -= sub_width_c * (crop_left + crop_right)
        height -= (2 - frame_mbs_only) * sub_height_c * (crop_top + crop_bottom)
    return {
        "profile_idc": profile,
        "level_idc": level,
        "chroma_format_idc": chroma_format_idc,
        "frame_mbs_only": frame_mbs_only,
        "direct_8x8_inference": direct_8x8_inference,
        "max_num_ref_frames": max_num_ref_frames,
        "log2_max_frame_num": log2_max_frame_num,
        "poc_type": poc_type,
        "log2_max_poc_lsb": log2_max_poc_lsb,
        "width": width,
        "height": height,
    }


def parse_pps(nal):
    require((nal[0] & 31) == 8 and len(nal) > 1, "not a PPS NAL")
    bits = Bits(rbsp(nal[1:]))
    pps_id = bits.ue()
    sps_id = bits.ue()
    entropy_coding_mode = bits.bit()
    return {"pps_id": pps_id, "sps_id": sps_id,
            "entropy_coding_mode": entropy_coding_mode}


def parse_metrics(path):
    text = path.read_text()
    require(text.startswith("driver=cedrus card=cedrus-enc\n"),
            f"{path}: unexpected driver/card")
    rows = METRIC_ROW.findall(text)
    require(rows, f"{path}: no frame rows")
    packets = []
    for expected, (frame, latency, size, flags, index) in enumerate(rows):
        require(int(frame) == expected, f"{path}: non-contiguous frame rows")
        require(int(size) > 0, f"{path}: zero-sized packet")
        packets.append({
            "frame": int(frame), "latency_ms": int(latency), "bytes": int(size),
            "flags": int(flags, 16), "capture_index": int(index),
        })
    summary = SUMMARY.search(text)
    require(summary, f"{path}: missing frames/encoded_bytes summary")
    require(int(summary[1]) == len(packets),
            f"{path}: summary frame count disagrees with rows")
    require(sum(int(p["bytes"]) for p in packets) == int(summary[2]),
            f"{path}: summary encoded_bytes disagrees with packet sizes")
    fmt = FORMAT_ROW.search(text)
    return {
        "text": text, "rows": packets,
        "encoded_bytes": int(summary[2]),
        "format": ({"width": int(fmt[1]), "height": int(fmt[2]),
                    "fourcc": fmt[3], "stride": int(fmt[4]), "size": int(fmt[5])}
                   if fmt else None),
    }


def scan_capture(data, packets):
    """Split by metrics and validate every packet's Annex B NAL structure."""
    require(sum(p["bytes"] for p in packets) == len(data),
            "metrics packet sizes do not account for capture")
    pos = 0
    parsed = []
    intact_by_index = {}
    for packet in packets:
        chunk = data[pos:pos + packet["bytes"]]
        pos += packet["bytes"]
        require(chunk.startswith((b"\x00\x00\x01", b"\x00\x00\x00\x01")),
                f"frame {packet['frame']}: capture packet not Annex B")
        nals = [(m.start(), m.end()) for m in START.finditer(chunk)]
        require(nals[0][0] == 0, f"frame {packet['frame']}: start code not at zero")
        types = []
        payloads = []
        for index, (start, end) in enumerate(nals):
            require(end < len(chunk), f"frame {packet['frame']}: empty NAL unit")
            header = chunk[end]
            require(not (header & 0x80), f"frame {packet['frame']}: forbidden_zero_bit set")
            types.append(header & 31)
            next_start = nals[index + 1][0] if index + 1 < len(nals) else len(chunk)
            payloads.append(chunk[end:next_start])
        require(types == [7, 8, 5],
                f"frame {packet['frame']}: expected one SPS/PPS/IDR, got NAL types {types}")
        parsed.append((types, payloads))
        intact_by_index[packet["capture_index"]] = (
            intact_by_index.get(packet["capture_index"], 0) + 1)
    return parsed, intact_by_index


def verify_probe(probe, capture_path, metrics_path, label):
    """Cross-check one archived decoder probe against its files."""
    metrics = parse_metrics(metrics_path)
    rows = metrics["rows"]
    decode = probe["decode"]
    frames = decode["frames"]
    dims = decode["dims"]
    require(frames == len(rows),
            f"{label}: report frames {frames} != metrics rows {len(rows)}")
    require(probe["capture_bytes"] == metrics["encoded_bytes"],
            f"{label}: capture_bytes disagrees with metrics byte sum")
    require(probe.get("metrics_sha256") == sha256(metrics_path.read_bytes()),
            f"{label}: metrics_sha256 mismatch")
    if probe.get("stride") is not None and metrics["format"]:
        require(probe["stride"] == metrics["format"]["stride"],
                f"{label}: report stride disagrees with S_FMT")
        require(probe.get("raw_sizeimage") == metrics["format"]["size"],
                f"{label}: report raw_sizeimage disagrees with S_FMT")
    require(dims.get("format") == 0 and dims.get("w", 0) > 0 and dims.get("h", 0) > 0,
            f"{label}: invalid decoded dimensions")
    matched = decode.get("matched_patches")
    if matched is not None:
        require(matched == f"{frames * 8}/{frames * 8}",
                f"{label}: matched_patches disagrees with frame count")
    worst = decode.get("worst_yuv")
    if worst is not None:
        require(len(worst) == 3 and max(worst) <= 3,
                f"{label}: worst_yuv exceeds archived threshold")
    neg = probe.get("negative_control")
    if neg is not None:
        require(neg.get("rejected") is True, f"{label}: negative control not rejected")
        require(neg.get("frames_decoded") == frames - 1,
                f"{label}: negative control frame count unexpected")
        require(any(item.get("rc") == NEG_RC for item in neg.get("err_codes", [])),
                f"{label}: negative control lacks invalid-data error")
    perf_frames = probe.get("perf", {}).get("frames")
    if perf_frames is not None:
        require(perf_frames == frames, f"{label}: perf frames mismatch")
    if capture_path is not None and capture_path.is_file():
        data = capture_path.read_bytes()
        require(len(data) == probe["capture_bytes"],
                f"{label}: capture size mismatch")
        require(sha256(data) == probe["capture_sha256"],
                f"{label}: capture hash mismatch")
        parsed, intact_by_index = scan_capture(data, rows)
        nals = probe.get("nals")
        if nals is not None:
            require(nals.get("forbidden_bits") == 0,
                    f"{label}: report records forbidden bit")
            for key, value in nals.items():
                match = re.fullmatch(r"cap(\d+)_intact", key)
                if match:
                    index = int(match[1])
                    require(value == intact_by_index.get(index, 0),
                            f"{label}: intact count mismatch for capture index {index}")
            require(sum(intact_by_index.values()) == frames,
                    f"{label}: intact packets != decoded frames")
        sps0 = parse_sps(parsed[0][1][0])
        pps0 = parse_pps(parsed[0][1][1])
        for packet_types, payloads in parsed:
            sps = parse_sps(payloads[0])
            pps = parse_pps(payloads[1])
            require(sps == sps0 and pps == pps0,
                    f"{label}: parameter sets change between packets")
        require(sps0["width"] == dims["w"] and sps0["height"] == dims["h"],
                f"{label}: SPS geometry {sps0['width']}x{sps0['height']} "
                f"disagrees with reported {dims['w']}x{dims['h']}")
        require(sps0["profile_idc"] == 77 and sps0["max_num_ref_frames"] == 1 and
                sps0["frame_mbs_only"] == 1 and pps0["entropy_coding_mode"] == 0,
                f"{label}: capture is not the archived Main/CAVLC/1-ref progressive subset")
        return (f"PASS {label}: {frames} all-IDR {sps['width']}x{sps['height']} "
                f"frames; SPS/PPS/packets and report hashes verified")
    require(frames == len(rows), f"{label}: missing capture and inconsistent metrics")
    return (f"PASS {label}: {frames} frames; archived metrics/report hashes verified "
            f"(capture not archived)")


def verify_report_320(report_path):
    directory = report_path.parent
    report = json.loads(report_path.read_text())
    verify_common_report(report)
    capture = directory / "capture.h264"
    metrics_path = directory / "metrics.txt"
    metrics = parse_metrics(metrics_path)
    data = capture.read_bytes()
    require(report["capture_bytes"] == len(data) == metrics["encoded_bytes"],
            "320x240: capture size mismatch")
    require(report["capture_sha256"] == sha256(data), "320x240: capture hash mismatch")
    positive = report["positive_decode"]
    require(positive["frames_decoded"] == len(metrics["rows"]) == 8,
            "320x240: decoded frame count mismatch")
    require(positive.get("err_codes") == [] and positive.get("stderr") == "",
            "320x240: positive decode reported errors")
    require(positive["dims_formats_unique"] == [{"w": 320, "h": 240, "format": 0}],
            "320x240: decoded dimensions mismatch")
    bars = report["fixture_color_bars"]
    require(bars["pass"] is True and bars["matched_patches"] == 64 and
            bars["total_patches"] == 64 and len(bars["per_frame"]) == 8,
            "320x240: colour fixture check incomplete")
    require(max(bars["maxerr_yuv"]) <= 3, "320x240: colour error above threshold")
    neg = report["negative_control"]
    require(neg["rejected"] is True and neg["frames_decoded"] == 7 and
            any(item.get("rc") == NEG_RC for item in neg["err_codes"]),
            "320x240: negative control mismatch")
    parsed, _ = scan_capture(data, metrics["rows"])
    sps = parse_sps(parsed[0][1][0])
    pps = parse_pps(parsed[0][1][1])
    require((sps["width"], sps["height"]) == (320, 240),
            "320x240: SPS geometry mismatch")
    require(sps["profile_idc"] == 77 and sps["max_num_ref_frames"] == 1 and
            sps["frame_mbs_only"] == 1 and pps["entropy_coding_mode"] == 0,
            "320x240: capture is not the archived Main/CAVLC/1-ref progressive subset")
    return ("PASS 320x240: 8 all-IDR 320x240 frames; report, colour fixture "
            "and negative control verified")


def verify_common_report(report):
    versions = report.get("library_versions", {})
    require(versions.get("avcodec") == "62.11.100" and
            versions.get("avutil") == "60.8.100" and
            versions.get("avformat") == "62.3.100",
            "unexpected archived libavcodec versions")
    abi = report.get("abi_check") or report.get("abi_self_check") or {}
    require(abi.get("status") == "PASS", "archived ABI check did not pass")


def verify_all(root=EVIDENCE):
    checked = 0
    lines = []
    for directory in ("2026-12-10", "2026-12-11", "2026-12-11-create-bufs"):
        count = verify_manifest(root / directory)
        lines.append(f"PASS manifest {directory}: {count} files verified")
        checked += 1
    lines.append(verify_report_320(root / "2026-12-10/320x240/verify.json"))
    checked += 1

    mapping_2026_12_10 = {
        "2026-12-10/720p/verify.json": {
            "720p_nv12_8f": ("cap_720p_nv12_8f.h264", "metrics_720p_nv12_8f.txt"),
            "720p_nv12_90f": (None, "metrics_720p_nv12_90f.txt"),
        },
        "2026-12-10/800x480/verify.json": {
            "nv12_8f": ("cap_nv12_8f.h264", "metrics_nv12_8f.txt"),
            "nv12_90f": (None, "metrics_nv12_90f.txt"),
            "rgba_8f_partial_frame0_only": ("cap_rgba_8f.h264", "metrics_rgba_8f.txt"),
        },
    }
    for report_rel, probes in mapping_2026_12_10.items():
        report_path = root / report_rel
        report = json.loads(report_path.read_text())
        verify_common_report(report)
        for key, (capture_name, metrics_name) in probes.items():
            require(key in report["probes"], f"{report_rel}: missing probe {key}")
            capture_path = report_path.parent / capture_name if capture_name else None
            metrics_path = report_path.parent / metrics_name
            lines.append(verify_probe(report["probes"][key], capture_path,
                                      metrics_path, f"{report_rel}:{key}"))
            checked += 1

    mapping_2026_12_11 = {
        "2026-12-11/verified-8f.json": {
            "nv12_8f": ("cap_nv12_8f.h264", "metrics_nv12_8f.txt"),
            "rgba_8f": ("cap_rgba_8f.h264", "metrics_rgba_8f.txt"),
        },
        "2026-12-11/verified-90f.json": {
            "rgba_90f": ("cap_rgba_90f.h264", "metrics_rgba_90f.txt"),
        },
        "2026-12-11-create-bufs/verified-matrix.json": {
            "p0": ("p0-capture.h264", "p0-metrics.txt"),
            "p1": ("p1-capture.h264", "p1-metrics.txt"),
            "p2": ("p2-capture.h264", "p2-metrics.txt"),
            "p3": ("p3-capture.h264", "p3-metrics.txt"),
            "p4": ("p4-capture.h264", "p4-metrics.txt"),
            "p5": ("p5-capture.h264", "p5-metrics.txt"),
            "p6": ("p6-capture.h264", "p6-metrics.txt"),
            "p6r": ("p6r-capture.h264", "p6r-metrics.txt"),
        },
    }
    for report_rel, probes in mapping_2026_12_11.items():
        report_path = root / report_rel
        report = json.loads(report_path.read_text())
        verify_common_report(report)
        for key, (capture_name, metrics_name) in probes.items():
            require(key in report["probes"], f"{report_rel}: missing probe {key}")
            lines.append(verify_probe(report["probes"][key], report_path.parent / capture_name,
                                      report_path.parent / metrics_name,
                                      f"{report_rel}:{key}"))
            checked += 1
    return lines, checked


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=pathlib.Path, default=EVIDENCE,
                        help="evidence directory (default: in-repo evidence)")
    parser.add_argument("--quiet", action="store_true", help="print only the final count")
    args = parser.parse_args()
    try:
        lines, checked = verify_all(args.root)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    if not args.quiet:
        print("\n".join(lines))
    print(f"PASS decoded-evidence: {checked} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
