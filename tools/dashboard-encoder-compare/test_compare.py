"""Offline tests; FFmpeg integration when RUN_FFMPEG_TESTS=1."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import compare as c
import fixture as f

HERE = Path(__file__).resolve().parent
SMOKE = HERE.parent/"cedrus-smoke"


class Tests(unittest.TestCase):
    def test_fixture_matches_legacy_c(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp)/"smoke"
            subprocess.run(["cc","-std=c11","-O2",str(SMOKE/"smoke.c"),"-o",str(binary)],check=True)
            data = subprocess.check_output([str(binary),"--fixture","nv12"])
            self.assertEqual(hashlib.sha256(data).hexdigest(),f.digest("smoke","nv12"))

    def test_order_and_chroma(self):
        data = list(f.frames("smoke"))
        raw = b"".join(f.packed(x,"yuv420p") for x in data)
        self.assertEqual(c.quality("smoke",raw)["worst_mae"],[0,0,0])
        data[0],data[1]=data[1],data[0]
        with self.assertRaisesRegex(ValueError,"marker/order"):
            c.quality("smoke",b"".join(f.packed(x,"yuv420p") for x in data))

    def test_colour_swap_detected(self):
        raw = b"".join(y+v+u for y,u,v in f.frames("colour"))
        q = c.quality("colour",raw)
        self.assertEqual(q["worst_mae"][0],0)
        self.assertGreater(q["worst_mae"][1],8)
        self.assertGreater(q["worst_mae"][2],8)

    def test_nals(self):
        self.assertEqual(c.nal_types(bytes.fromhex("00000001670100000168010000016501")),[7,8,5])
        for data in (b"x",bytes.fromhex("0000018701"),bytes.fromhex("000001")):
            with self.assertRaises(ValueError):
                c.nal_types(data)

    def test_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"metrics.txt"
            text=("setup_ms=3\nframe=0 latency_ms=1 bytes=10\n"
                  "frame=1 latency_ms=2 bytes=20\n"
                  "frames=2 encoded_bytes=30 wall_ms=9 user_us=2000 sys_us=3000 maxrss_kib=10 status=unverified\n")
            p.write_text(text)
            m=c.metrics(p,2,30)
            self.assertEqual(m["frame_us"],[1000,2000])
            self.assertEqual(m["cpu_us"],5000)
            us = text.replace("setup_ms=3","setup_us=3000").replace(
                "latency_ms=1","latency_us=1000").replace(
                "latency_ms=2","latency_us=2000").replace("wall_ms=9","wall_us=9000")
            p.write_text(us)
            self.assertEqual(c.metrics(p,2,30),dict(m,timing_resolution_us=1))
            for bad in (text.replace("setup_ms=3","setup_ms=3 setup_us=3"),
                        text.replace("latency_ms=1","latency_ms=1 latency_us=1"),
                        text.replace("wall_ms=9","wall_ms=9 wall_us=9"),
                        text.replace("latency_ms=1","latency_us=1000"),
                        text.replace("wall_ms=9","wall_us=9000"),
                        text.replace("latency_ms=1","latency_ms=1 latency_ms=2")):
                p.write_text(bad)
                with self.assertRaisesRegex(ValueError,"mixed timing units|duplicate timing metric"):
                    c.metrics(p,2,30)
            for bad in (text.replace("unverified","failed"),
                        text.replace("frame=1","frame=0"),
                        text.replace("encoded_bytes=30","encoded_bytes=29")):
                p.write_text(bad)
                with self.assertRaises(ValueError):
                    c.metrics(p,2,30)

    def pair(self):
        a=dict(metadata=dict(fixture="colour",source_sha256="a",input_sha256="b",
            input_format="nv12",fps=30,width=800,height=480,frames=60,
            device="test-device",kernel="test-build",firmware="test-firmware",
            environment="experimental",color_range="limited",profile="Main",
            rate_control="CQP",gop=1,b_frames=0,measurement_protocol="test",
            backend="hardware",timing_boundary="submit_to_capture_dequeue",
            setup_boundary="test",wall_boundary="test",
            cma_free_before_kib=100,cma_free_min_kib=80,cma_free_after_kib=100,
            dma_before_kib=0,dma_peak_kib=20,dma_after_kib=0,irq_delta=8),
            profile="Main",level=31,color_range="tv",color_space="unknown",
            color_primaries="unknown",color_transfer="unknown",probed_fps="30/1",ffmpeg="test",
            quality={"mean_mae":[.1,.2,.3],"worst_mae":[.2,.3,.4]})
        b=copy.deepcopy(a)
        b["metadata"].update(backend="software",timing_boundary="x264_encode_call")
        return a,b

    def test_compare_boundaries_and_resource_evidence(self):
        a,b=self.pair()
        r=c.compare(a,b,[2,2,2],1)
        self.assertNotIn("frame_median_us",r["comparable_metrics"])
        self.assertIn("cpu_us",r["comparable_metrics"])
        self.assertEqual(r["runs"][0]["observed_system_memory"]["cma_free_drop_kib"],20)
        b["metadata"]["dma_peak_kib"]=None
        with self.assertRaisesRegex(ValueError,"missing resource"):
            c.compare(a,b,[2,2,2],1)

    def test_compare_rejects_mismatch(self):
        for key,value in (("environment","stock"),("kernel","other"),
                          ("input_sha256","other"),("gop",30),("profile","Baseline")):
            a,b=self.pair()
            b["metadata"][key]=value
            with self.assertRaisesRegex(ValueError,"incomparable"):
                c.compare(a,b,[2,2,2],1)
        a,b=self.pair()
        b["quality"]["mean_mae"][2]=7
        with self.assertRaisesRegex(ValueError,"not matched"):
            c.compare(a,b,[2,2,2],1)
        with self.assertRaisesRegex(ValueError,"safety gate"):
            c.compare(a,b,[255,255,255],255)

    def test_compare_rejects_malformed_quality_planes(self):
        for values in ([], [0], [0,0], [0,0,0,0], [0,float("nan"),0],
                       [0,float("inf"),0], [0,-1,0], [0,False,0], [0,"0",0]):
            with self.subTest(values=values):
                a,b=self.pair()
                with self.assertRaisesRegex(ValueError,"quality limits"):
                    c.compare(a,b,values,1)
                for run_index in (0,1):
                    for field in ("mean_mae","worst_mae"):
                        pair=self.pair()
                        pair[run_index]["quality"][field]=values
                        with self.assertRaisesRegex(ValueError,field):
                            c.compare(*pair,[2,2,2],1)
        for tolerance in (float("nan"),float("inf"),-1,False,"1"):
            with self.assertRaisesRegex(ValueError,"quality tolerance"):
                c.compare(*self.pair(),[2,2,2],tolerance)

    @unittest.skipUnless(os.getenv("RUN_FFMPEG_TESTS")=="1","requires FFmpeg/libx264")
    def test_real_captures_and_sweep(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            report=c.sweep("smoke",p/"sweep")
            self.assertEqual(len(report["runs"]),5)
            self.assertTrue(all(r["all_idr"] for r in report["runs"][:4]))
            self.assertFalse(report["runs"][4]["all_idr"])
            self.assertTrue(all(r["quality"]["worst_mae"][0]<2 for r in report["runs"]))
            raw=p/"raw.h264"
            raw.write_bytes(bytes.fromhex((SMOKE/"fixtures/v851se-20261208-nv12.hex").read_text()))
            with self.assertRaises(ValueError):
                c.inspect("smoke",raw)
            repaired=p/"repaired.h264"
            repaired.write_bytes(subprocess.check_output([sys.executable,
                                 str(SMOKE/"reconstruct-captured-headers.py"),"nv12"]))
            self.assertFalse(c.inspect("smoke",repaired)["all_idr"])

    @unittest.skipUnless(os.getenv("RUN_FFMPEG_TESTS")=="1","requires FFmpeg/libx264")
    def test_load_run_attested_metadata(self):
        # Test-only generated stream and fabricated metrics. Never a benchmark.
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            f.write("smoke","yuv420p",p/"input.yuv")
            c.command("ffmpeg","-nostdin","-n","-v","error","-f","rawvideo",
                      "-pixel_format","yuv420p","-video_size","320x240","-framerate","10",
                      "-i",str(p/"input.yuv"),"-c:v","libx264","-threads","1",
                      "-preset","ultrafast","-tune","zerolatency","-qp","26",
                      "-g","1","-f","h264",str(p/"output.h264"))
            observed=c.inspect("smoke",p/"output.h264")
            size=observed["bytes"]
            lengths=[size//8]*7+[size-7*(size//8)]
            metric="setup_us=100\n"+"".join(
                f"frame={i} latency_us=100 bytes={b}\n" for i,b in enumerate(lengths))
            metric+=f"frames=8 encoded_bytes={size} wall_us=1000 user_us=500 sys_us=200 maxrss_kib=10 status=unverified\n"
            (p/"metrics.txt").write_text(metric)
            meta=dict(fixture="smoke",width=320,height=240,frames=8,fps=10,
                      source_sha256=f.digest("smoke"),input_sha256=f.digest("smoke"),
                      input_format="yuv420p",output_sha256=observed["sha256"],
                      metrics_sha256=hashlib.sha256(metric.encode()).hexdigest(),
                      backend="software",raw_output=True,exit_code=0,environment="host",
                      device="synthetic test",kernel="test",firmware="test",encoder_build="test",
                      rate_control="CQP",settings="test QP26",profile=observed["profile"],
                      color_range="limited",gop=1,b_frames=0,measurement_protocol="legacy-smoke-v1",
                      timing_boundary="x264_encode_call",setup_boundary="test",wall_boundary="test")
            (p/"run.json").write_text(json.dumps(meta))
            self.assertEqual(c.load_run(p)["metrics"]["cpu_us"],700)
            for key,value,error in (("raw_output",False,"repaired"),("exit_code",1,"failed"),
                                    ("input_sha256","bad","input hash"),("gop",30,"all-IDR"),
                                    ("output_sha256","bad","stream hash"),
                                    ("metrics_sha256","bad","metrics hash"),
                                    ("timing_boundary","other","legacy timing")):
                (p/"run.json").write_text(json.dumps(dict(meta,**{key:value})))
                with self.assertRaisesRegex(ValueError,error):
                    c.load_run(p)

    @unittest.skipUnless(os.getenv("RUN_FFMPEG_TESTS")=="1","requires FFmpeg/libx264")
    def test_colour_real_encode(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            f.write("colour","yuv420p",p/"input.yuv")
            c.command("ffmpeg","-nostdin","-n","-v","error","-f","rawvideo",
                      "-pixel_format","yuv420p","-video_size","800x480","-framerate","30",
                      "-i",str(p/"input.yuv"),"-c:v","libx264","-profile:v","baseline",
                      "-threads","1","-preset","ultrafast","-tune","zerolatency","-qp","26",
                      "-g","1","-f","h264",str(p/"output.h264"))
            r=c.inspect("colour",p/"output.h264")
            self.assertTrue(r["all_idr"])
            self.assertTrue(all(e<2 for e in r["quality"]["worst_mae"]))


if __name__=="__main__":
    unittest.main()
