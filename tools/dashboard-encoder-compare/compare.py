#!/usr/bin/env python3
"""Host-only AVC dashboard comparison. Reject incomparable runs, never touch devices."""
import argparse
import json
import math
import re
import statistics
import subprocess
import sys
from pathlib import Path
from hashlib import sha256
from fractions import Fraction

from fixture import FIXTURES, digest, frames, write

MAX_STREAM = 32*1024*1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def command(*args):
    result = subprocess.run(args, capture_output=True, timeout=120)
    require(result.returncode == 0 and not result.stderr.strip(),
            f"{args[0]} exited {result.returncode}: {result.stderr.decode(errors='replace')}")
    return result.stdout


def nal_types(data):
    require(data.startswith((b"\x00\x00\x01", b"\x00\x00\x00\x01")),
            "not Annex B")
    units = re.split(rb"\x00\x00\x00?\x01", data)[1:]
    require(all(u and not u[0]&128 for u in units), "invalid NAL")
    return [u[0]&31 for u in units]


def quality(name, raw):
    w, h, n, _ = FIXTURES[name]
    ysize = w*h
    fsize = ysize*3//2
    require(len(raw) == n*fsize, "decoded byte count mismatch")
    errors = []
    # Identify the moving bar from independent top-row means. Overlapping marker
    # windows are distinguished by their full row pattern, not just peak value.
    templates = []
    expected = list(frames(name))
    for y, _, _ in expected:
        templates.append([sum(y[r*w+x] for r in range(8, 24))/16 for x in range(w)])
    for i, planes in enumerate(expected):
        actual = raw[i*fsize:(i+1)*fsize]
        row = [sum(actual[r*w+x] for r in range(8, 24))/16 for x in range(w)]
        scores = [sum(abs(a-b) for a,b in zip(row,t)) for t in templates]
        require(scores[i] < min(scores[:i]+scores[i+1:]), f"frame {i}: marker/order mismatch")
        errors.append([sum(abs(a-b) for a,b in zip(actual[start:start+len(p)], p))/len(p)
                       for start,p in zip((0,ysize,ysize+ysize//4), planes)])
    return {"mean_mae": [statistics.mean(v) for v in zip(*errors)],
            "worst_mae": [max(v) for v in zip(*errors)], "frame_mae": errors}



def sps_timing(path, n):
    """Read VUI timing rather than trusting raw H264 demuxer FPS guesses."""
    result = subprocess.run(["ffmpeg","-nostdin","-v","info","-xerror","-f","h264",
                             "-i",str(path),"-map","0:v:0","-c:v","copy",
                             "-bsf:v","trace_headers","-frames:v",str(n+1),
                             "-f","null","-"], capture_output=True, timeout=120)
    require(result.returncode==0, "SPS trace failed")
    fields = ("frame_mbs_only_flag","vui_parameters_present_flag",
              "timing_info_present_flag","num_units_in_tick","time_scale",
              "fixed_frame_rate_flag")
    sections = []
    for line in result.stderr.decode(errors="replace").splitlines():
        if not line.startswith("[trace_headers @"):
            continue
        if line.rstrip().endswith("Sequence Parameter Set"):
            sections.append({})
        if not sections:
            continue
        for field in fields:
            match = re.search(r"\b"+field+r"\s+[01]+\s+=\s+(\d+)\s*$",line)
            if match:
                require(field not in sections[-1],f"duplicate SPS timing field {field}")
                sections[-1][field] = int(match[1])
    require(sections,"no parsed SPS timing evidence")
    rates = set()
    for s in sections:
        if (s.get("frame_mbs_only_flag")==s.get("vui_parameters_present_flag")==
            s.get("timing_info_present_flag")==s.get("fixed_frame_rate_flag")==1
            and s.get("num_units_in_tick",0)>0 and s.get("time_scale",0)>0):
            rates.add(str(Fraction(s["time_scale"],2*s["num_units_in_tick"])))
        else:
            rates.add(None)
    return {"fixed_progressive_fps":next(iter(rates)) if len(rates)==1 else None,
            "sps_count":len(sections)}

def inspect(name, path):
    w,h,n,fps = FIXTURES[name]
    require(0 < path.stat().st_size <= MAX_STREAM, "invalid stream size")
    data = path.read_bytes()
    types = nal_types(data)
    require({5,7,8} <= set(types), "missing SPS/PPS/IDR")
    probe = json.loads(command("ffprobe","-v","error","-f","h264","-show_streams",
                              "-show_packets","-show_frames","-of","json",str(path)))
    streams = probe["streams"]
    require(len(streams)==1 and streams[0]["codec_name"]=="h264", "not single AVC stream")
    s = streams[0]
    require(s["pix_fmt"]=="yuv420p" and (s["width"],s["height"])==(w,h),
            "unexpected coded pixel format or dimensions")
    # ffprobe interleaves packet/frame records when both requested.
    records = probe.get("packets_and_frames", [])
    packets = [r for r in records if r["type"]=="packet"] or probe.get("packets", [])
    decoded = [r for r in records if r["type"]=="frame"] or probe.get("frames", [])
    require(len(packets)==len(decoded)==n, "access unit or frame count mismatch")
    offset = 0
    all_idr = True
    for p in packets:
        pos,size = int(p["pos"]),int(p["size"])
        require(pos==offset and size>0 and pos+size<=len(data), "incomplete packet coverage")
        au = nal_types(data[pos:pos+size])
        all_idr &= 5 in au and not any(t in au for t in (1,2,3,4,19,20,21))
        offset += size
    require(offset==len(data), "unparsed stream bytes")
    require(all((f["width"],f["height"])==(w,h) for f in decoded), "frame dimension change")
    all_idr &= all(f["key_frame"]==1 and f["pict_type"]=="I" for f in decoded)
    raw = command("ffmpeg","-nostdin","-v","error","-xerror","-err_detect","explode",
                  "-f","h264","-i",str(path),"-map","0:v:0","-fps_mode","passthrough",
                  "-frames:v",str(n+1),"-pix_fmt","yuv420p","-f","rawvideo","-")
    q = quality(name,raw)
    return {"sha256":sha256(data).hexdigest(),"bytes":len(data),"frames":n,
            "all_idr":bool(all_idr),"profile":s.get("profile"),"level":s.get("level"),
            "color_range":s.get("color_range","unknown"),
            "color_space":s.get("color_space","unknown"),
            "color_primaries":s.get("color_primaries","unknown"),
            "color_transfer":s.get("color_transfer","unknown"),
            "probed_fps":s.get("r_frame_rate"),"sps_timing":sps_timing(path,n),"quality":q,
            "ffmpeg":command("ffmpeg","-version").decode().splitlines()[0]}


def metrics(path,n,size):
    """Parse actual stderr from cedrus-smoke and x264-smoke without inventing data."""
    setup = None
    summary = None
    latencies = []
    unit = None
    for line in path.read_text().splitlines():
        pairs = re.findall(r"(\w+)=([^\s]+)",line)
        kv = dict(pairs)
        timing_keys = {"setup_us", "setup_ms", "latency_us", "latency_ms",
                       "wall_us", "wall_ms"}
        timing_pairs = [k for k, _ in pairs if k in timing_keys]
        require(len(timing_pairs) == len(set(timing_pairs)),
                "duplicate timing metric")
        units = {k.rsplit("_", 1)[1] for k in timing_pairs}
        require(len(units) <= 1 and (unit is None or not units or unit in units),
                "mixed timing units")
        if "setup_us" in kv or "setup_ms" in kv:
            require(setup is None,"duplicate setup")
            unit = "us" if "setup_us" in kv else "ms"
            setup = int(kv["setup_"+unit])*(1000 if unit=="ms" else 1)
        if "frame" in kv:
            require(unit is not None and int(kv["frame"])==len(latencies),
                    "invalid frame metric order")
            latencies.append((int(kv["latency_"+unit])*(1000 if unit=="ms" else 1),
                              int(kv["bytes"])))
        if "status" in kv and "encoded_bytes" in kv:
            require(summary is None,"duplicate summary")
            summary = kv
    require(summary is not None and summary["status"]=="unverified", "failed or missing summary")
    require(setup is not None and len(latencies)==n and int(summary["frames"])==n,
            "incomplete timing metrics")
    require(int(summary["encoded_bytes"])==size==sum(b for _,b in latencies),
            "metric byte count mismatch")
    result = {"setup_us":setup,"frame_us":[t for t,_ in latencies],
              "wall_us":int(summary["wall_"+unit])*(1000 if unit=="ms" else 1),
              **{k:int(summary[k]) for k in ("user_us","sys_us","maxrss_kib")}}
    require(all(v>=0 for k,v in result.items() if k!="frame_us")
            and all(t>=0 and b>0 for t,b in latencies)
            and result["wall_us"]>0 and result["maxrss_kib"]>0,
            "invalid resource/timing values")
    result["cpu_us"] = result["user_us"]+result["sys_us"]
    result["frame_median_us"] = statistics.median(result["frame_us"])
    result["frame_max_us"] = max(result["frame_us"])
    result["timing_resolution_us"] = 1000 if unit=="ms" else 1
    return result


def load_run(directory):
    meta = json.loads((directory/"run.json").read_text())
    name = meta["fixture"]
    w,h,n,fps = FIXTURES[name]
    require(meta["source_sha256"]==digest(name), "canonical fixture hash mismatch")
    require(meta["input_sha256"]==digest(name,meta["input_format"]), "input hash mismatch")
    require(meta["fps"]==fps and meta["width"]==w and meta["height"]==h
            and meta["frames"]==n,"workload mismatch")
    require(meta["raw_output"] is True,"repaired output is not eligible")
    require(meta["exit_code"]==0,"encoder failed")
    require(meta["backend"] in ("hardware","software"),"unknown backend")
    require(meta["input_format"] in ("nv12","yuv420p"),"unsupported input format")
    require(meta["color_range"]=="limited","fixture is limited range")
    require(meta["environment"] in ("stock","experimental","host"),"unknown environment")
    for key in ("device","kernel","firmware","encoder_build","rate_control","settings",
                "measurement_protocol","timing_boundary","setup_boundary","wall_boundary"):
        require(isinstance(meta[key],str) and meta[key].strip(),f"missing {key}")
    require(meta["gop"]==1 and meta["b_frames"]==0,"not configured all-IDR")
    result = inspect(name,directory/"output.h264")
    require(result["all_idr"],"not independently verified all-IDR")
    require(result["color_range"] in ("unknown","tv"),"decoded range incompatible")
    require(result["profile"]==meta["profile"],"signalled profile mismatch")
    require(result["sps_timing"]["fixed_progressive_fps"]==str(fps),"SPS fixed progressive frame rate mismatch")
    require(meta["output_sha256"]==result["sha256"],"stream hash mismatch")
    metric_path = directory/"metrics.txt"
    require(meta["metrics_sha256"]==sha256(metric_path.read_bytes()).hexdigest(), "metrics hash mismatch")
    result["metrics"] = metrics(metric_path,n,result["bytes"])
    # The original harnesses have deliberately different frame timing boundaries.
    legacy_boundary = ("submit_to_capture_dequeue" if result["metrics"]["timing_resolution_us"] == 1000
                       else "x264_encode_call")
    if meta["measurement_protocol"] == "legacy-smoke-v1":
        require(meta["timing_boundary"] == legacy_boundary, "incorrect legacy timing boundary")
    # Observed memory, not process attribution: samples must be taken with the
    # same protocol on an idle system, and may be unavailable on stock kernels.
    for key in ("cma_free_before_kib","cma_free_min_kib","cma_free_after_kib",
                "dma_before_kib","dma_peak_kib","dma_after_kib","irq_delta"):
        value = meta.get(key)
        require(value is None or (type(value) is int and value>=0),f"invalid {key}")
    cma = [meta.get(k) for k in ("cma_free_before_kib","cma_free_min_kib","cma_free_after_kib")]
    dma = [meta.get(k) for k in ("dma_before_kib","dma_peak_kib","dma_after_kib")]
    if all(v is not None for v in cma):
        require(cma[1]<=min(cma[0],cma[2]),"invalid CMA minimum")
    if all(v is not None for v in dma):
        require(dma[1]>=max(dma[0],dma[2]),"invalid DMA peak")
    result["metadata"] = meta
    return result


def validate_planes(values, label):
    require(isinstance(values, (list, tuple)) and len(values)==3,
            f"{label}: expected exactly three Y/U/V values")
    require(all(type(v) in (int, float) and math.isfinite(v) and v>=0 for v in values),
            f"{label}: invalid quality value")


def compare(a,b,thresholds,tolerance):
    validate_planes(thresholds, "quality limits")
    require(type(tolerance) in (int, float) and math.isfinite(tolerance) and tolerance>=0,
            "invalid quality tolerance")
    for run in (a,b):
        for field in ("mean_mae","worst_mae"):
            validate_planes(run["quality"][field], field)
    am,bm = a["metadata"],b["metadata"]
    require({am["backend"],bm["backend"]}=={"software","hardware"},"need both backends")
    for key in ("fixture","source_sha256","input_sha256","input_format","fps","width","height",
                "frames","device","kernel","firmware","environment","color_range","profile",
                "rate_control","gop","b_frames","measurement_protocol"):
        require(am[key]==bm[key],f"incomparable {key}")
    for key in ("profile","level","color_range","color_space","color_primaries","color_transfer",
                "ffmpeg"):
        require(a[key]==b[key],f"incomparable bitstream {key}")
    caps = (12,8,8) if am["fixture"]=="smoke" else (8,8,8)
    require(all(t<=cap for t,cap in zip(thresholds,caps)), "quality limits exceed fixture safety gate")
    for run in (a,b):
        require(all(v<=t for v,t in zip(run["quality"]["worst_mae"],thresholds)),
                "decoded quality exceeds per-plane limit")
    require(all(abs(x-y)<=tolerance for x,y in
                zip(a["quality"]["mean_mae"],b["quality"]["mean_mae"])),
            "mean decoded quality not matched")
    require(am["environment"]!="host","host-only result is not target performance")
    # Do not ratio heterogeneous timing boundaries or unknown kernel memory.
    comparable = ["bytes","cpu_us","maxrss_kib"]
    for field,boundary in (("setup_us","setup_boundary"),("wall_us","wall_boundary"),
                           ("frame_median_us","timing_boundary"),("frame_max_us","timing_boundary")):
        if am[boundary]==bm[boundary]:
            comparable.append(field)
    for key in ("cma_free_before_kib","cma_free_min_kib","cma_free_after_kib",
                "dma_before_kib","dma_peak_kib","dma_after_kib","irq_delta"):
        if am.get(key) is None or bm.get(key) is None:
            raise ValueError(f"missing resource evidence: {key}")
    for run in (a,b):
        m = run["metadata"]
        run["observed_system_memory"] = {
            "cma_free_drop_kib":m["cma_free_before_kib"]-m["cma_free_min_kib"],
            "cma_free_after_delta_kib":m["cma_free_after_kib"]-m["cma_free_before_kib"],
            "dma_peak_growth_kib":m["dma_peak_kib"]-m["dma_before_kib"],
            "dma_after_delta_kib":m["dma_after_kib"]-m["dma_before_kib"],
            "irq_delta":m["irq_delta"]}
    comparable += ["cma_free_drop_kib","dma_peak_growth_kib","irq_delta"]
    return {"status":"matched_target_comparison",
            "colour_validated":am["fixture"]=="colour",
            "synthetic_performance_only":True,"head_unit_acceptance_verified":False,
            "comparable_metrics":comparable,
            "quality_limits":thresholds,"quality_tolerance":tolerance,"runs":[a,b]}



def sweep(name, directory):
    """Reproduce #850's host-only x264 settings; never report device performance."""
    directory.mkdir(parents=False,exist_ok=False)
    source = directory/"source.yuv"
    write(name,"yuv420p",source)
    w,h,n,fps = FIXTURES[name]
    results = []
    for qp,gop in [(q,1) for q in (22,26,30,34)]+[(26,n if name=="smoke" else 30)]:
        path = directory/f"x264-qp{qp}-gop{gop}.h264"
        args = ["ffmpeg","-nostdin","-n","-v","error","-f","rawvideo",
                "-pixel_format","yuv420p","-video_size",f"{w}x{h}",
                "-framerate",str(fps),"-i",str(source),"-frames:v",str(n),
                "-c:v","libx264","-profile:v","baseline","-preset","ultrafast",
                "-tune","zerolatency","-qp",str(qp),"-g",str(gop),"-threads","1",
                "-x264-params","scenecut=0:open-gop=0:repeat-headers=1:bframes=0",
                "-pix_fmt","yuv420p","-f","h264",str(path)]
        command(*args)
        result = inspect(name,path)
        require(result["all_idr"]==(gop==1),"unexpected random access workload")
        results.append({"qp":qp,"gop":gop,"command":args,**result})
    report = {"status":"host_only_quality_size","fixture":name,
              "source_sha256":digest(name),"runs":results}
    (directory/"results.json").write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    return report

def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd",required=True)
    f = sub.add_parser("fixture")
    f.add_argument("name",choices=FIXTURES)
    f.add_argument("format",choices=("nv12","yuv420p"))
    f.add_argument("output",type=Path)
    i = sub.add_parser("inspect")
    i.add_argument("name",choices=FIXTURES)
    i.add_argument("stream",type=Path)
    sw = sub.add_parser("sweep")
    sw.add_argument("name",choices=FIXTURES)
    sw.add_argument("directory",type=Path)
    c = sub.add_parser("compare")
    c.add_argument("a",type=Path)
    c.add_argument("b",type=Path)
    c.add_argument("--max-mae",type=float,nargs=3,required=True,metavar=("Y","U","V"))
    c.add_argument("--quality-tolerance",type=float,required=True)
    args = p.parse_args()
    if args.cmd=="fixture":
        write(args.name,args.format,args.output)
        result = {"sha256":digest(args.name,args.format),"source_sha256":digest(args.name),
                  "fixture":args.name,"format":args.format,"geometry":FIXTURES[args.name]}
    elif args.cmd=="inspect":
        result = inspect(args.name,args.stream)
    elif args.cmd=="sweep":
        result = sweep(args.name,args.directory)
    else:
        result = compare(load_run(args.a),load_run(args.b),args.max_mae,args.quality_tolerance)
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=="__main__":
    try:
        main()
    except (ValueError,KeyError,OSError,TypeError,subprocess.SubprocessError) as exc:
        print(f"rejected: {exc}",file=sys.stderr)
        sys.exit(2)
