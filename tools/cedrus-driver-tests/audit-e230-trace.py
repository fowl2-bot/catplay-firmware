#!/usr/bin/env python3
"""Check opt-in E230 trace (#459) for allocation and packet inconsistencies.

Single encoder context, one run, untruncated ordered log. Offline only.
The logged DMA addresses are intended addresses, not MMIO readback.
"""
import argparse
import itertools
import json
import re
from dataclasses import dataclass
from pathlib import Path

MARK = re.compile(r"\be230 (dma|header|done) (.*)$")
FAULT = re.compile(r"\bPage fault for (0x[0-9a-fA-F]+) \(master (\d+), dir (rd|wr)\)")
DEC = re.compile(r"[0-9]+")
HEX = re.compile(r"(?:0x)?[0-9a-fA-F]+")
LIMIT = 1 << 40  # 32-bit register with 256-byte address units.
KINDS = (
    ("dma", "pic cap coded size y c stride height"),
    ("dma", "cap mb mv deblock"),
    ("dma", "cap aux qdata qinfo lbc coef refqdata refqinfo reflbc refcoef"),
    ("header", "cap bits"),
    ("done", "cap bits size"),
)
METRIC = re.compile(r"^frame=(\d+) latency_ms=(\d+) bytes=(\d+) flags=(0x[0-9a-f]+) capture_index=(\d+)$", re.M)


def number(value, base):
    pattern = DEC if base == 10 else HEX
    if not pattern.fullmatch(value):
        raise ValueError(f"invalid numeric field: {value!r}")
    return int(value, base)


@dataclass(frozen=True)
class Span:
    name: str
    start: int
    size: int

    @property
    def end(self):
        return self.start + self.size

    def contains(self, address):
        return self.start <= address < self.end

    def overlaps(self, other):
        return self.start < other.end and other.start < self.end


def span(name, addr, size):
    return Span(name, number(addr, 16), number(size, 10))


def allocation(name, value):
    pieces = value.split("/")
    if len(pieces) != 2:
        raise ValueError(f"invalid {name} address/size field")
    return span(name, *pieces)


def fields(payload):
    out = {}
    for token in payload.split():
        key, sep, value = token.partition("=")
        if not sep or not key or not value or key in out:
            raise ValueError(f"invalid or duplicate trace field: {token!r}")
        out[key] = value
    return out


def parse(log):
    jobs, faults, records = [], [], []
    for line in log.splitlines():
        fault = FAULT.search(line)
        if fault:
            faults.append((len(jobs) if records else None, int(fault[1], 16), int(fault[2]), fault[3]))
        match = MARK.search(line)
        if not match:
            continue
        kind, f = match[1], fields(match[2])
        phase = len(records)
        if kind == "header" and phase == 3 and set(f) == {"cap", "error"}:
            if number(f["cap"], 10) != number(records[0]["cap"], 10):
                raise ValueError("header error capture index mismatch")
            if not re.fullmatch(r"-[1-9][0-9]*", f["error"]):
                raise ValueError("invalid header error")
            records.append(f)
            jobs.append(records)
            records = []
            continue
        want_kind, want_fields = KINDS[phase]
        if kind != want_kind or set(f) != set(want_fields.split()):
            raise ValueError(f"job {len(jobs)}: unexpected trace phase {phase}; incomplete/interleaved log")
        if records and number(f["cap"], 10) != number(records[0]["cap"], 10):
            raise ValueError("capture index mismatch; interleaved log")
        records.append(f)
        if len(records) == len(KINDS):
            jobs.append(records)
            records = []
    if records:
        jobs.append(records)  # retain partial job evidence, but fail completeness.
    if not jobs:
        raise ValueError("no E230 trace jobs")
    return jobs, faults


def audit(log, fmt, width, height, metrics=None):
    if fmt not in ("nv12", "rgba") or width <= 0 or height <= 0 or width % 16 or height % 16:
        raise ValueError("expected explicit NV12/RGBA, positive 16-aligned geometry")
    jobs, faults = parse(log)
    rows = METRIC.findall(metrics) if metrics is not None else None
    errors, reports = [], []
    previous = None
    ranges_by_job = []
    known = {}

    for i, j in enumerate(jobs):
        f = j[0]
        cap = number(f["cap"], 10)
        picture = number(f["pic"], 10)
        stride = number(f["stride"], 10)
        actual_height = number(f["height"], 10)
        bpp = 4 if fmt == "rgba" else 1
        step = 16 * bpp
        errs = []
        if actual_height != height or stride < width*bpp or stride % step or stride > 32*width:
            errs.append("raw geometry incompatible with explicit format/dimensions")
        raw_size = stride * actual_height * (3 if fmt == "nv12" else 2) // 2
        raw = span("raw", f["y"], str(raw_size))
        coded = span("coded", f["coded"], f["size"])
        c = number(f["c"], 16)
        # #459 logs helper-derived chroma address before the RGBA zeroing.
        # Therefore don't treat the logged C address as a programmed address
        # in RGBA mode; it may be a computed but unused offset.
        if fmt == "nv12" and c != raw.start + stride*height:
            errs.append("NV12 chroma address differs from contiguous plane offset")
        spans = [raw, coded]
        aux = coef = None
        if len(j) >= 2:
            spans.extend(allocation(k, j[1][k]) for k in ("mb", "mv", "deblock"))
        if len(j) >= 3:
            a = j[2]
            aux, coef = (allocation(k, a[k]) for k in ("aux", "coef"))
            spans.extend([aux, coef])
            current = tuple(number(a[k], 16) for k in ("qdata", "qinfo", "lbc")) + (coef.start,)
            refs = tuple(number(a[k], 16) for k in ("refqdata", "refqinfo", "reflbc", "refcoef"))
            if not (current[0] == aux.start < current[1] < current[2] < aux.end):
                errs.append("current qdata/qinfo/lbc not ordered within auxiliary allocation")
            if any(addr % 256 or addr >= LIMIT for addr in current+refs):
                errs.append("auxiliary address not representable in 256-byte units")
            if refs != current:
                if previous is None or refs != previous[0]:
                    errs.append("reference tuple not current or previous completed job")
                else:
                    # Only identical same-role aux/coef allocations may be
                    # shared. An exact overlap with coded/raw/scratch is
                    # still a conflict, even when base AND length match.
                    for ref in previous[1]:
                        if not any(s.name == ref.name and s.start == ref.start and s.size == ref.size for s in spans):
                            spans.append(Span("ref_"+ref.name, ref.start, ref.size))
            identity = (coded.start, coded.size, aux.start, aux.size, coef.start, coef.size)
            if cap in known and identity != known[cap]:
                errs.append("capture allocation changed during single-context trace")
            known[cap] = identity
        for s in spans:
            if s.size <= 0 or s.start >= LIMIT or s.end > LIMIT:
                errs.append(f"{s.name} invalid address extent")
            if s.name != "raw" and s.start % 256:
                errs.append(f"{s.name} base not 256-byte aligned")
        for a, b in itertools.combinations(spans, 2):
            if a.overlaps(b):
                errs.append(f"DMA extent overlap: {a.name}/{b.name}")
        ranges_by_job.append(spans)

        report = {"job": i, "picture_index": picture, "capture_index": cap, "stride": stride,
                  "isp_stride_mbs": stride//step,
                  "avc_stride_div48_source": (stride//16+47)//48,
                  "avc_stride_div48_pixel_candidate": (stride//step+47)//48,
                  "avc_para1_vendor_initial_candidate": (width+3071)//3072,
                  "raw_bytes": raw_size, "coded_bytes": coded.size,
                  "status": "incomplete"}
        if len(j) == 4 and "error" in j[3]:
            errs.append(f"header error {j[3]['error']}")
            report["status"] = "header_error"
        elif len(j) == 5:
            header, done = number(j[3]["bits"], 10), number(j[4]["bits"], 10)
            done_size = number(j[4]["size"], 10)
            report.update(header_bits=header, done_bits=done, status="complete")
            if not 0 < header <= done <= coded.size*8 or done % 8 or done_size != coded.size:
                errs.append("header/completion length outside coded buffer or inconsistent")
            if rows is not None:
                if i >= len(rows) or int(rows[i][0]) != i or int(rows[i][4]) != cap or int(rows[i][2])*8 != done:
                    errs.append("DQBUF metrics disagree with trace sequence/index/payload")
            if aux is not None and coef is not None:
                previous = (current, [aux, coef])
        else:
            errs.append("incomplete job trace; no successful completion")
        report["errors"] = errs
        reports.append(report)
        errors.extend(f"job {i}: {e}" for e in errs)

    if rows is not None and (len(rows) != len(jobs) or
                             sum(r["status"] == "complete" for r in reports) != len(rows)):
        errors.append("trace and metrics frame counts/completion disagree")

    fault_reports = []
    for index, address, master, direction in faults:
        # Fault after the last done event cannot be attributed to a completed
        # job. If a partial job was retained, it occupies exactly this index.
        spans = ranges_by_job[index] if index is not None and index < len(ranges_by_job) else []
        matches = [s.name for s in spans if s.contains(address)]
        adjacent = [s.name for s in spans if address == s.end]
        fault_reports.append({"job": index if spans else None, "address": hex(address),
                              "master": master, "direction": direction,
                              "known_ranges_containing": matches,
                              "known_ranges_ending_at": adjacent})
        errors.append(f"IOMMU {direction} fault (master {master})")
    return {"result": "inconsistent" if errors else "trace-consistent",
            "jobs": reports, "faults": fault_reports, "errors": errors,
            "limitations": "Intended DMA extents only; no actual hardware readback, hidden allocations, "
                           "DMA mapping lifetime proof or decoded-bitstream verification."}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("trace", type=Path)
    p.add_argument("--format", choices=("nv12","rgba"), required=True)
    p.add_argument("--width", type=int, required=True)
    p.add_argument("--height", type=int, required=True)
    p.add_argument("--metrics", type=Path)
    a = p.parse_args()
    try:
        report = audit(a.trace.read_text(), a.format, a.width, a.height,
                       a.metrics.read_text() if a.metrics else None)
    except (OSError, ValueError, IndexError) as e:
        p.exit(2, f"invalid trace: {e}\n")
    print(json.dumps(report, indent=2))
    return int(report["result"] != "trace-consistent")


if __name__ == "__main__":
    raise SystemExit(main())
