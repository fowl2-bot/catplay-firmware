#!/usr/bin/env python3
"""Offline host runner for the standalone x264 CPU baseline (#819).

Compiles x264-smoke.c against a caller-supplied or pkg-config x264, runs the
fixed eight-frame synthetic fixture, validates every metrics line, optionally
checks decoded output through the independent cedrus-smoke checker, and writes
report.json. No devices, network, vendor libraries or stock processes.
"""
import argparse
import hashlib
import importlib.util
import json
import pathlib
import shlex
import shutil
import statistics
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
SOURCE = HERE / "x264-smoke.c"
CHECKER = HERE.parent / "cedrus-smoke" / "check-output.py"

if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import fixture  # noqa: E402


def _kv(line, required, context):
    tokens = line.split()
    if not tokens or any("=" not in token for token in tokens):
        raise ValueError(f"{context}: malformed key=value line")
    parsed = {}
    for token in tokens:
        key, value = token.split("=", 1)
        if key in parsed:
            raise ValueError(f"{context}: duplicate key {key}")
        parsed[key] = value
    if set(parsed) != set(required):
        raise ValueError(f"{context}: unexpected keys {sorted(parsed)}")
    return parsed


def parse_metrics(text):
    """Parse and strictly validate x264-smoke stderr contract."""
    backend = setup = summary = None
    frame_lines = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("backend="):
            if backend is not None:
                raise ValueError("duplicate backend line")
            backend = _kv(line, ("backend", "build", "width", "height",
                                 "threads", "gop", "qp", "fps"), "backend")
        elif line.startswith("setup_us="):
            if setup is not None:
                raise ValueError("duplicate setup_us line")
            setup = _kv(line, ("setup_us",), "setup")
        elif line.startswith("frame="):
            row = _kv(line, ("frame", "latency_us", "bytes"), "frame")
            index = int(row["frame"])
            if index in frame_lines or not 0 <= index < fixture.FRAMES:
                raise ValueError(f"invalid or duplicate frame index {index}")
            frame_lines[index] = row
        elif line.startswith("frames="):
            if summary is not None:
                raise ValueError("duplicate summary line")
            summary = _kv(line, ("frames", "encoded_bytes", "wall_us",
                                 "user_us", "sys_us", "maxrss_kib", "status"),
                          "summary")
        else:
            raise ValueError(f"unexpected metrics line: {line!r}")
    if backend is None or setup is None or summary is None:
        raise ValueError("incomplete metrics output")
    expected_backend = {
        "backend": "x264", "width": "320", "height": "240", "threads": "1",
        "gop": "1", "qp": "26", "fps": "10/1",
    }
    for key, value in expected_backend.items():
        if backend[key] != value:
            raise ValueError(f"backend contract mismatch {key}={backend[key]!r}")
    build = int(backend["build"])
    if build <= 0:
        raise ValueError("invalid x264 build")
    if set(frame_lines) != set(range(fixture.FRAMES)):
        raise ValueError("missing per-frame latency lines")
    latencies, sizes = [], []
    for index in range(fixture.FRAMES):
        latency = int(frame_lines[index]["latency_us"])
        size = int(frame_lines[index]["bytes"])
        if latency < 0 or size <= 0:
            raise ValueError(f"invalid frame {index} metrics")
        latencies.append(latency)
        sizes.append(size)
    if int(summary["frames"]) != fixture.FRAMES:
        raise ValueError("wrong frame count")
    if summary["status"] != "unverified":
        raise ValueError("unexpected metrics status")
    values = {key: int(summary[key]) for key in
              ("encoded_bytes", "wall_us", "user_us", "sys_us", "maxrss_kib")}
    if values["encoded_bytes"] != sum(sizes):
        raise ValueError("encoded_bytes does not match per-frame bytes")
    if values["wall_us"] <= 0 or values["user_us"] < 0 or \
            values["sys_us"] < 0 or values["maxrss_kib"] <= 0:
        raise ValueError("invalid process metrics")
    return {
        "backend": "x264",
        "x264_build": build,
        "width": fixture.W,
        "height": fixture.H,
        "threads": 1,
        "gop": 1,
        "qp": 26,
        "fps": "10/1",
        "setup_us": int(setup["setup_us"]),
        "frame_latency_us": latencies,
        "frame_bytes": sizes,
        "frames": fixture.FRAMES,
        "encoded_bytes": values["encoded_bytes"],
        "wall_us": values["wall_us"],
        "user_us": values["user_us"],
        "sys_us": values["sys_us"],
        "maxrss_kib": values["maxrss_kib"],
        "status": "unverified",
    }


def _stats(values):
    return {"min": min(values), "median": statistics.median(values),
            "max": max(values)}


def summarize(runs):
    if not runs:
        raise ValueError("no runs to summarize")
    fields = {
        "setup_us": [r["setup_us"] for r in runs],
        "total_frame_latency_us": [sum(r["frame_latency_us"]) for r in runs],
        "wall_us": [r["wall_us"] for r in runs],
        "user_us": [r["user_us"] for r in runs],
        "sys_us": [r["sys_us"] for r in runs],
        "maxrss_kib": [r["maxrss_kib"] for r in runs],
        "encoded_bytes": [r["encoded_bytes"] for r in runs],
    }
    result = {name: _stats(values) for name, values in fields.items()}
    result["per_frame_latency_us"] = [
        _stats([r["frame_latency_us"][i] for r in runs])
        for i in range(fixture.FRAMES)
    ]
    return result


def resolve_x264_args(args):
    if args.x264_cflags is not None or args.x264_libs is not None:
        return shlex.split(args.x264_cflags or ""), shlex.split(args.x264_libs or "")
    pkg_config = shutil.which("pkg-config")
    if not pkg_config or subprocess.run(
            [pkg_config, "--exists", "x264"], capture_output=True).returncode != 0:
        raise RuntimeError(
            "x264 development files not found via pkg-config; pass "
            "--x264-cflags and --x264-libs for an offline/pinned build")
    cflags = subprocess.run([pkg_config, "--cflags", "x264"],
                            capture_output=True, text=True, check=True).stdout
    libs = subprocess.run([pkg_config, "--libs", "x264"],
                          capture_output=True, text=True, check=True).stdout
    return shlex.split(cflags), shlex.split(libs)


def compile_harness(cc, binary, cflags, libs):
    command = [cc, "-O2", "-std=c11", "-Wall", "-Wextra", "-Werror",
               "-pedantic", str(SOURCE), "-o", str(binary), *cflags, *libs]
    completed = subprocess.run(command, capture_output=True, text=True,
                               timeout=120)
    if completed.returncode != 0:
        raise RuntimeError(
            f"compile failed ({completed.returncode}): "
            f"{completed.stderr.strip() or completed.stdout.strip()}")
    return command


def _have_ffmpeg():
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def check_decoded(path):
    if not CHECKER.is_file():
        raise RuntimeError(f"independent checker missing: {CHECKER}")
    spec = importlib.util.spec_from_file_location("cedrus_check_output", CHECKER)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load independent checker")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = module.check(path, require_idr=True)
    if result.get("status") != "decoded_fixture_pass":
        raise RuntimeError("independent decoder did not report pass")
    return result


def run_benchmark(args):
    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    cc = args.cc or shutil.which("cc")
    if not cc:
        raise RuntimeError("no C compiler found; pass --cc")
    cflags, libs = resolve_x264_args(args)
    binary = out_dir / "x264-smoke"
    compile_command = compile_harness(cc, binary, cflags, libs)
    cc_version = subprocess.run([cc, "--version"], capture_output=True,
                                text=True, timeout=10).stdout.splitlines()
    runs = []
    for index in range(1, args.runs + 1):
        bitstream = out_dir / f"run{index}.h264"
        metrics_path = out_dir / f"run{index}.metrics"
        with bitstream.open("wb") as stdout, metrics_path.open("wb") as stderr:
            completed = subprocess.run([str(binary)], stdout=stdout,
                                       stderr=stderr, timeout=args.timeout)
        metrics_text = metrics_path.read_text()
        if completed.returncode != 0:
            raise RuntimeError(f"run {index} exited {completed.returncode}: "
                               f"{metrics_text.strip()}")
        metrics = parse_metrics(metrics_text)
        if bitstream.stat().st_size != metrics["encoded_bytes"]:
            raise RuntimeError(f"run {index}: bitstream size mismatch")
        if args.skip_decode:
            decode = {"status": "skipped_by_flag"}
        elif not _have_ffmpeg():
            if args.require_decode:
                raise RuntimeError("--require-decode requested but ffmpeg/"
                                   "ffprobe are unavailable")
            decode = {"status": "skipped_missing_ffmpeg"}
        else:
            decode = check_decoded(bitstream)
        bitstream_bytes = bitstream.read_bytes()
        run = {
            "run": index,
            "bitstream": bitstream.name,
            "bitstream_sha256": hashlib.sha256(bitstream_bytes).hexdigest(),
            "metrics_file": metrics_path.name,
            "decode": decode,
        }
        run.update(metrics)
        runs.append(run)
    report = {
        "schema": "stock-encoder-bench-report/v1",
        "scope": "host CPU only; not target ELF ABI or dongle result",
        "fixture": fixture.manifest(),
        "build": {
            "cc": cc,
            "cc_version": cc_version[0] if cc_version else None,
            "x264_cflags": cflags,
            "x264_libs": libs,
            "x264_build": runs[0]["x264_build"],
            "compile_command": compile_command,
        },
        "runs": runs,
        "summary": summarize(runs),
    }
    report_path = out_dir / "report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n")
    return report, report_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=pathlib.Path, required=True)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--cc", help="C compiler (default: cc)")
    parser.add_argument("--x264-cflags", help="x264 compile flags (default: pkg-config)")
    parser.add_argument("--x264-libs", help="x264 link flags (default: pkg-config)")
    parser.add_argument("--timeout", type=float, default=60.0,
                        help="per-run timeout in seconds")
    decode = parser.add_mutually_exclusive_group()
    decode.add_argument("--skip-decode", action="store_true",
                        help="do not invoke the independent decoder")
    decode.add_argument("--require-decode", action="store_true",
                        help="fail if ffmpeg/ffprobe are unavailable")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be >= 1")
    try:
        report, report_path = run_benchmark(args)
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"benchmark: error: {exc}", file=sys.stderr)
        return 1
    decode_status = sorted({run["decode"]["status"] for run in report["runs"]})
    print(f"report={report_path} runs={len(report['runs'])} "
          f"fixture_sha256={report['fixture']['sha256']} "
          f"decode={','.join(decode_status)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
