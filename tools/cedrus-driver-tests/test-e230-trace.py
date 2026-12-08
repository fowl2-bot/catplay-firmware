#!/usr/bin/env python3
"""Synthetic trace cases (not hardware evidence)."""
import importlib.util
import pathlib
import sys
import unittest

path = pathlib.Path(__file__).with_name("audit-e230-trace.py")
spec = importlib.util.spec_from_file_location("trace_audit", path)
m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = m
spec.loader.exec_module(m)

def job(cap=0, coded=0x400000, stride=800, height=480, raw=0x100000,
        aux=0x600000, coef=0x700000, refs=None, done=True, rgba=False):
    qdata, qinfo, lbc = aux, aux+0x1000, aux+0x2000
    refs = refs or (qdata,qinfo,lbc,coef)
    r0,r1,r2,r3 = refs
    lines = [
        f"[  1.0] cedrus 1c0e000.video-codec: e230 dma pic={cap} cap={cap} coded={coded:08x} size=1048576 y={raw:08x} c={raw+stride*height:08x} stride={stride} height={height}",
        f"e230 dma cap={cap} mb=00800000/8192 mv=00810000/16384 deblock=00820000/4096",
        f"e230 dma cap={cap} aux={aux:08x}/65536 qdata={qdata:08x} qinfo={qinfo:08x} lbc={lbc:08x} coef={coef:08x}/16384 refqdata={r0:08x} refqinfo={r1:08x} reflbc={r2:08x} refcoef={r3:08x}",
        f"e230 header cap={cap} bits=264",
    ]
    if done:
        lines.append(f"e230 done cap={cap} bits=800 size=1048576")
    return "\n".join(lines)

class TestTrace(unittest.TestCase):
    def audit(self, log, **kw):
        return m.audit(log, kw.pop("fmt","nv12"), 800, 480, **kw)

    def test_good(self):
        r=self.audit(job(), metrics="frame=0 latency_ms=4 bytes=100 flags=0x4009 capture_index=0\n")
        self.assertEqual(r["result"],"trace-consistent")
        self.assertEqual(r["jobs"][0]["raw_bytes"],576000)

    def test_distinct_reference(self):
        r=self.audit(job()+"\n"+job(cap=1,coded=0x500000,aux=0x900000,coef=0xa00000,
                                    refs=(0x600000,0x601000,0x602000,0x700000)))
        self.assertEqual(r["result"],"trace-consistent")

    def test_alias(self):
        r=self.audit(job(aux=0x400000))
        self.assertIn("DMA extent overlap: coded/aux", r["jobs"][0]["errors"])

    def test_adjacent_not_overlap(self):
        r=self.audit(job(coded=0x500000,aux=0x600000))
        self.assertEqual(r["result"],"trace-consistent")

    def test_reference_overlap(self):
        r=self.audit(job()+"\n"+job(cap=1,coded=0x600000,aux=0x900000,coef=0xa00000,
                                    refs=(0x600000,0x601000,0x602000,0x700000)))
        self.assertIn("DMA extent overlap: coded/ref_aux",r["jobs"][1]["errors"])

    def test_reference_exact_alias(self):
        prior = job().replace("aux=00600000/65536", "aux=00600000/1048576")
        r=self.audit(prior+"\n"+job(cap=1,coded=0x600000,aux=0x900000,coef=0xa00000,
                                   refs=(0x600000,0x601000,0x602000,0x700000)))
        self.assertIn("DMA extent overlap: coded/ref_aux",r["jobs"][1]["errors"])

    def test_fault_before_first_job_unattributed(self):
        r=self.audit("Page fault for 0x400000 (master 0, dir wr)\n"+job())
        self.assertIsNone(r["faults"][0]["job"])

    def test_rgba_stride_candidate(self):
        r=self.audit(job(stride=3200),fmt="rgba")
        j=r["jobs"][0]
        self.assertEqual((j["raw_bytes"], j["isp_stride_mbs"], j["avc_stride_div48_source"],
                          j["avc_stride_div48_pixel_candidate"],
                          j["avc_para1_vendor_initial_candidate"]),(1536000,50,5,2,1))
        self.assertEqual(r["result"],"trace-consistent")

    def test_bad_geometry(self):
        r=self.audit(job(stride=800),fmt="rgba")
        self.assertIn("raw geometry incompatible",r["errors"][0])

    def test_fault_and_incomplete(self):
        r=self.audit(job(done=False)+"\nsun50i-iommu 2010000.iommu: Page fault for 0x18ca00 (master 0, dir rd)")
        self.assertEqual(r["result"],"inconsistent")
        self.assertEqual(r["faults"][0]["known_ranges_ending_at"],["raw"])
        self.assertEqual(r["faults"][0]["known_ranges_containing"],[])
        self.assertEqual(r["jobs"][0]["status"],"incomplete")

    def test_fault_after_done_unattributed(self):
        r=self.audit(job()+"\nPage fault for 0x400000 (master 0, dir wr)")
        self.assertIsNone(r["faults"][0]["job"])

    def test_header_failure(self):
        r=self.audit(job().split("e230 header")[0]+"e230 header cap=0 error=-110")
        self.assertEqual(r["jobs"][0]["status"],"header_error")

    def test_wrong_index(self):
        with self.assertRaises(ValueError):
            self.audit(job().replace("done cap=0","done cap=1"))

    def test_invalid_length_and_metrics(self):
        r=self.audit(job().replace("bits=800","bits=799"),
                     metrics="frame=0 latency_ms=4 bytes=100 flags=0x4009 capture_index=0\n")
        self.assertEqual(r["result"],"inconsistent")
        self.assertEqual(len(r["errors"]),2)

    def test_changed_capture_allocation(self):
        r=self.audit(job()+"\n"+job(coded=0x500000))
        self.assertIn("capture allocation changed",r["errors"][0])

    def test_malformed_allocation(self):
        with self.assertRaises(ValueError):
            self.audit(job().replace("mb=00800000/8192", "mb=00800000"))

    def test_missing_log(self):
        with self.assertRaises(ValueError):
            self.audit("no relevant trace")

    def test_bad_address_units(self):
        r=self.audit(job(coded=0x400001))
        self.assertIn("coded base not 256-byte aligned",r["jobs"][0]["errors"])

if __name__ == "__main__":
    unittest.main()
