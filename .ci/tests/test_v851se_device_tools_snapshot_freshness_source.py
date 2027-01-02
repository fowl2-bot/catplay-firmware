"""Offline-only source invariants for optional firmware snapshot anti-replay.

Native Rust tests in tools.rs remain authoritative when a Rust compiler and
non-heavy cargo build resource are available. This checks source drift only.
"""
from pathlib import Path
import re
import unittest

ROOT=Path(__file__).resolve().parents[2]
TOOLS=ROOT/'meta-carlinkit/recipes-bsp/carlinkit-otalib/src/web/tools.rs'


class ToolsSnapshotFreshnessSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text=TOOLS.read_text()

    def test_private_files_remain_nofollow_owned_single_link_and_0600(self):
        for token in ('O_NOFOLLOW','O_DIRECTORY','O_CLOEXEC','before.st_uid != uid',
                      'before.st_nlink != 1','(before.st_mode & 0o7777) != 0o600',
                      '(parent_st.st_mode & 0o7777) != 0o700',
                      'after.st_ino != before.st_ino'):
            with self.subTest(token=token):self.assertIn(token,self.text)

    def test_active_routes_read_bounded_same_boot_private_snapshots(self):
        pattern=r'fn load_active_snapshot\(.*?read_private_snapshot\(.*?Some\(ctx.now_unix\),\s*Some\(ctx.now_monotonic_ms\)'
        self.assertRegex(self.text,re.compile(pattern,re.S))
        for endpoint,name in (('/api/v1/events','events-v1.json'),
                              ('/api/v1/diagnostics/headunit','headunit-v1.json'),
                              ('/api/v1/media/now-playing','now-playing-v1.json'),
                              ('/api/v1/diagnostics/bt-metrics','bt-metrics-v1.json'),
                              ('/api/v1/diagnostics/unknown-protocol','unknown-protocol-v1.json')):
            start=self.text.index('if req.path == "'+endpoint+'"')
            tail=self.text[start:start+1000]
            with self.subTest(endpoint=endpoint):
                self.assertIn('load_active_snapshot(',tail)
                self.assertIn(name,tail)
                self.assertIn('503 Service Unavailable',tail)

    def test_single_boot_walltime_and_monotonic_event_guard(self):
        for token in ('elapsed_ms.div_ceil(1000)', 'now_ts.checked_sub(elapsed_secs)',
                      'i64::from(before.st_mtime) < boot_epoch',
                      'event.uptime_ms > boot_elapsed_ms',
                      'validate_events_current_boot(b, ctx.now_monotonic_ms)'):
            with self.subTest(token=token):self.assertIn(token,self.text)

    def test_headunit_handshake_and_file_time_both_bounded(self):
        self.assertIn('check_freshness(&doc.car_observed_at, now)?;',self.text)
        self.assertNotIn('let observed = parse_rfc3339(&doc.car_observed_at)?;',self.text)
        self.assertIn('Some(ctx.now_unix)',self.text)

    def test_real_rust_negative_fixtures_cover_prior_boot_future_and_stale_files(self):
        for token in ('now_unix() - 61', 'now_unix() - 55', 'now_unix() + 6',
                      'ctx.now_monotonic_ms = 1_000',
                      'fctx.now_monotonic_ms = 50',
                      '2026-11-23T08:58:00Z',
                      'set_mtime(&file, now_unix() - 2)'):
            with self.subTest(token=token):self.assertIn(token,self.text)

    def test_normal_routes_still_unwired_and_no_live_snapshot_authorization(self):
        self.assertIn('pub(super) fn route(',self.text)
        self.assertIn('let Some(ctx) = tools else {',self.text)
        self.assertIn('unwired_production_route_request_fails_closed_on_all_new_routes',self.text)
        for payload in ('events-v1.json','headunit-v1.json','now-playing-v1.json',
                        'bt-metrics-v1.json','unknown-protocol-v1.json'):
            self.assertEqual(self.text.count('c"'+payload+'"'),1)


if __name__=='__main__':unittest.main()
