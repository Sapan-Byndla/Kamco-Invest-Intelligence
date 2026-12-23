"""Offline tests for the daily library, outages and shared report/ticker path."""
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import research_reports as reports
import transport
from report_transport import ReportClient, LibraryUnavailable

NOW = datetime(2026, 12, 20, 6, 5, tzinfo=reports.ZONE)
POLICY = reports.BASE + "/robots.txt"


def listing(key, title, day="2026-12-20"):
    return (f'<div class="views-row"><div class="views-field-title"><a href="/node/{key}">'
            f'{title}</a></div><time datetime="{day}"></time></div>').encode()


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(reports, "DATA", Path(tmp)))
        self.db = self.enterContext(closing(reports.connect()))
        self.calls = []
        self.responses = {}
        self.enterContext(patch("transport.subprocess.run", side_effect=self.respond))
        self.enterContext(patch("transport.time.sleep"))

    def respond(self, cmd, *, stdout, **kwargs):
        url = cmd[cmd.index("--url") + 1]
        self.calls.append(url)
        status, body, extra = self.responses[url]
        header = f"HTTP/2 {status} status\r\ncf-ray: example\r\n{extra}\r\n"
        Path(cmd[cmd.index("--dump-header") + 1]).write_bytes(header.encode())
        stdout.write(body)
        return SimpleNamespace(returncode=0)

    def test_policy_403_does_not_invent_disallow_or_change_other_clients(self):
        self.responses = {POLICY: (403, b"denied", ""), reports.INDEX: (200, b"public library", "")}
        with self.assertLogs(level="WARNING"):
            self.assertEqual(ReportClient().retrieve(reports.INDEX), b"public library")
        general = transport.Client(reports.HOSTS)
        for _ in range(2):
            with self.assertRaisesRegex(transport.RobotsUnavailable, "robots.txt HTTP 403"):
                general.retrieve(reports.INDEX)
        self.assertEqual(self.calls, [POLICY, reports.INDEX, POLICY])

    def test_actual_disallow_policy_outages_and_unapproved_paths_stop_before_listing(self):
        for status, body in [(200, b"User-agent: *\nDisallow: /research/"), (401, b""),
                             (200, b"<!doctype html><html>Blocked"), (500, b""), (429, b"")]:
            self.responses[POLICY] = (status, body, "")
            self.calls.clear()
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, "robots.txt"):
                ReportClient().retrieve(reports.INDEX)
            self.assertEqual(self.calls, [POLICY])
        self.calls.clear()
        for path in ("/admin", "/sites/default/files/%2e%2e/report.pdf", "/research/archives?other=1"):
            with self.assertRaises(ValueError):
                ReportClient().retrieve(reports.BASE + path)
        self.assertFalse(self.calls)

    def test_cloudflare_challenge_pauses_all_series_once_then_recovers(self):
        self.responses = {POLICY: (403,b"",""), reports.INDEX: (403,b"hold","cf-mitigated: challenge\r\n")}
        with self.assertLogs(level="WARNING") as logs:
            reports.discover(self.db, ReportClient(), NOW, False)
            reports.discover(self.db, ReportClient(), NOW + timedelta(minutes=12), False)
        self.assertTrue(any("Cloudflare verification" in entry for entry in logs.output))
        self.assertEqual(self.calls, [POLICY, reports.INDEX])
        self.assertEqual(self.db.execute("SELECT count(*) FROM series_checks WHERE retry>0 AND checked IS NULL").fetchone()[0],18)
        entry = listing(600,"MENA Markets Daily Report - En") + listing(601,"MENA Markets Daily Report - Ar")
        self.responses={POLICY:(200,b"User-agent: *\nAllow: /",""), reports.INDEX:(200,entry,""),
                        reports.FILTERED+"456":(200,entry,"")}
        with patch.object(reports,"SERIES",[456]):
            reports.discover(self.db, ReportClient(), NOW+timedelta(minutes=16), False)
        self.assertEqual(self.db.execute("SELECT retry FROM series_checks WHERE series=456").fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM reports").fetchone()[0],2)

    def test_newer_daily_issue_can_come_from_latest_index(self):
        client = Mock()
        client.retrieve.return_value = listing(500, "Kuwait Market Daily Report - En","2026-12-17")
        latest = reports.parse_listing(listing(600, "Kuwait Market Daily Report - En") +
                                      listing(601, "Kuwait Market Daily Report - Ar") +
                                      listing(602, "MENA Markets Daily Report - Ar") +
                                      listing(603, "Kuwait Market Daily Report - Ar", "2026-12-21"))
        reports.collect_series(self.db,client,457,NOW,latest)
        self.assertEqual([r[0] for r in self.db.execute("SELECT id FROM reports ORDER BY id")],["600","601"])
        self.assertTrue(all(r[0]=="2026-12-20T07:00:00+03:00" for r in self.db.execute("SELECT available FROM reports")))

    def test_verified_table_triggers_local_ticker_refresh_before_summaries(self):
        with patch.object(reports,"prepare_performance",side_effect=[[{"key":"us"}],None]), \
             patch.object(reports.market_closes,"refresh") as refresh:
            reports.stage_markets(self.db,ReportClient(offline=True),NOW)
            reports.stage_markets(self.db,ReportClient(offline=True),NOW)
            refresh.assert_called_once_with("2026-12-20",cache_only=True)
        self.assertFalse(self.calls)
