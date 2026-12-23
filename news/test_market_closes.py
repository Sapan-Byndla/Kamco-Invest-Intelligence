import hashlib
import json
import sqlite3
import tempfile
import unittest

import fixture_register
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

import market_closes as closes


def report_quote(name, day, level, change):
    return dict(name=name, ar=closes.NAMES[name], session=day, level=level, change=change,
                kind="report", source="https://www.kamcoinvest.com/report", changeBasis="reported")


def cache_issue(store, day, raw, source=None):
    cache = store.parent / "research"
    (cache / "pdf").mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(raw).hexdigest()
    pdf = cache / "pdf" / (digest + ".pdf")
    pdf.write_bytes(raw)
    db = sqlite3.connect(cache / "reports.sqlite3")
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS reports(id,language,day,source,sha)")
        db.execute("CREATE TABLE IF NOT EXISTS series_issues(series,id,position)")
        db.execute("INSERT INTO series_issues VALUES(456,?,?)", (digest, 0 if source else 100))
        db.execute("INSERT INTO reports VALUES(?,'en',?,?,?)", (digest, day, source or "inbox:" + digest, digest))
    db.close()
    return pdf


class MarketCloseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture_register.install(cls)

    def test_bahrain_closure_and_reopening_use_the_exchange_calendar(self):
        name = "Bahrain All Share"
        prior = report_quote(name, "2026-12-15", 100, "0.0")
        [before] = closes.select_quotes({}, [prior], "2026-12-16")
        self.assertFalse(before.get("holiday"))
        for day in ("2026-12-17", "2026-12-18", "2026-12-19", "2026-12-20"):
            with self.subTest(edition=day):
                [row] = closes.select_quotes({}, [prior], day)
                self.assertEqual(row["session"], "2026-12-15")
                self.assertTrue(row["holiday"])
                self.assertFalse(row["carried"])
        self.assertEqual(closes.previous_weekday("QE 20 Index", "2026-12-17"), "2026-12-16")
        self.assertEqual(closes.previous_weekday(name, "2027-12-17"), "2027-12-16")

        history = {"2026-12-20": dict(version=3, quotes=[row], source=closes.INDEX)}
        [stale] = closes.select_quotes(history, [], "2026-12-21")
        self.assertTrue(stale["carried"])
        self.assertNotIn("holiday", stale)
        reopened = report_quote(name, "2026-12-20", 101.26, "1.3")
        [current] = closes.select_quotes(history, [reopened], "2026-12-21")
        self.assertEqual((current["previousSession"], current["change"]), ("2026-12-15", "1.26"))
        self.assertFalse(current["carried"])
        self.assertNotIn("holiday", current)
        self.assertTrue(row["holiday"])

    def test_bahrain_closure_does_not_hide_a_missing_or_invalid_close(self):
        day = "2026-12-17"
        name = "Bahrain All Share"
        others = [report_quote(n, "2026-12-16", 100, "0.0") for n in closes.NAMES if n != name]
        stale = report_quote(name, "2026-12-14", 99, "-1.0")
        invalid = report_quote(name, "2026-12-16", 101, "1.0")
        self.assertTrue(closes.missing_sessions(others + [stale, invalid], day))
        [row] = closes.select_quotes({}, [stale, invalid], day)
        self.assertEqual(row["session"], "2026-12-14")
        self.assertTrue(row["carried"])
        self.assertNotIn("holiday", row)

    def test_existing_holiday_snapshot_is_repaired_without_retries(self):
        day = "2026-12-17"
        name = "Bahrain All Share"
        quotes = [dict(report_quote(n, "2026-12-15" if n == name else "2026-12-16", 100, "0.0"),
                       carried=n == name) for n in closes.NAMES]
        previous = dict(date=day, version=3, checkedAt=day+"T07:55:00+03:00", quotes=quotes,
                        retryUntil="2026-12-18T00:00:00+03:00", source=closes.INDEX)
        with tempfile.TemporaryDirectory() as folder:
            store = Path(folder) / "market-closes.json"
            store.write_text(json.dumps({day: previous}))
            with patch.object(closes, "STORE", store), patch.object(closes, "datetime") as clock, \
                 patch.object(closes, "report_quotes") as reports, patch.object(closes, "Client") as network, \
                 patch.object(closes, "save_history", wraps=closes.save_history) as save:
                clock.now.return_value = datetime(2026, 12, 17, 10, 15, tzinfo=closes.ZONE)
                closes.refresh(day)
                closes.refresh(day)
                reports.assert_not_called()
                network.assert_not_called()
                save.assert_called_once()
            snapshot = json.loads(store.read_text())[day]
            self.assertIsNone(snapshot["retryUntil"])
            self.assertEqual(snapshot["checkedAt"], previous["checkedAt"])
            self.assertEqual([q["name"] for q in snapshot["quotes"] if q.get("holiday")], [name])
            self.assertFalse(any(q["carried"] for q in snapshot["quotes"]))
            self.assertFalse(closes.missing_sessions(snapshot["quotes"], day))

    def test_partial_report_requires_a_unique_market_date(self):
        texts = [
            "MENA Markets Daily Report December 15, 2026\n"
            "Kuwait   Premier Market Index  ▼  9,100.45  (0.2%)  YTD\n"
            "Kuwait All Share Index  ▲  8,654.54  0.1%  YTD\n"
            "UAE  FTSE NASDAQ Dubai UAE 20 Index  5,732.39  0.3%  YTD\n"
            "Saudi Arabia TADAWUL All Share Index  9,992.91  (1.2%)  YTD\n",
            "Boursa Kuwait Daily Report December 14, 2026",
            "Nasdaq Dubai Daily Report December 14, 2026",
            "Saudi Tadawul Daily Report December 14, 2026",
        ]
        pages = [Mock(extract_text=Mock(return_value=t)) for t in texts]
        with patch.object(closes, "PdfReader", return_value=Mock(pages=pages)):
            day, rows = closes.parse_report(b"test")
        self.assertEqual(day, "2026-12-15")
        self.assertEqual([(r["name"], r["session"], r["change"]) for r in rows], [
            ("Kuwait Premier Market Index", "2026-12-14", "-0.2"),
            ("Kuwait All Share Index", "2026-12-14", "0.1"),
            ("TADAWUL All Share Index", "2026-12-14", "-1.2"),
        ])

    def test_csv_accepts_only_completed_unambiguous_sessions(self):
        feed = dict(publisher="Exchange", licenseUrl="https://example.org/license", url="https://example.org/feed",
                    benchmarks={"KWI": "Kuwait All Share Index"},
                    columns=dict(session="date", symbol="id", close="end", previousClose="prev"))
        raw = b"""date,id,end,prev
2026-12-14,KWI,101.255,100
2026-12-14,KWI,101.255,100
2026-12-15,KWI,123,100
2026-12-13,KWI,122,100
2026-12-13,KWI,123,100
2026-12-14,OTHER,12,10
bad,KWI,12,10
2026-12-10,KWI,NaN,100
2026-12-09,KWI,12,0
"""
        with patch.object(closes, "Client") as client:
            client.return_value.retrieve.return_value = raw
            [quote] = closes.online_quotes(feed, "2026-12-15")
            client.return_value.retrieve.assert_called_once_with(feed["url"])
        self.assertEqual((quote["session"], quote["change"], quote["licenseUrl"]),
                         ("2026-12-14", "1.26", feed["licenseUrl"]))
        self.assertEqual(closes.percent(Decimal("99.9999"), Decimal("100")), "0.00")

    def test_freshest_source_per_market_and_return_precision(self):
        kw, sa, dubai, adx = [b[0] for b in closes.BENCHMARKS[1:5]]
        archive = [report_quote(kw, "2026-12-13", 100, "0.0"),
                   report_quote(adx, "2026-12-11", 5732.39, "0.3")]
        history = {"2026-12-14": dict(version=2, quotes=archive, source=closes.INDEX)}
        report = [report_quote(kw, "2026-12-14", 101.26, "1.3"),
                  report_quote(sa, "2026-12-14", 95, "-5.0"),
                  report_quote(dubai, "2026-12-14", 90, "-0.1")]
        online = [dict(report[1], kind="online", provider="Exchange", change="-5.02"),
                  dict(report[2], kind="online", provider="Exchange", session="2026-12-11"),
                  dict(report[0], kind="online", session="2026-12-15", level=999)]
        selected = {q["name"]: q for q in closes.select_quotes(history, online + report, "2026-12-15")}
        self.assertEqual(selected[kw]["change"], "1.26")
        self.assertEqual(selected[sa]["provider"], "Exchange")
        self.assertEqual(selected[dubai]["kind"], "report")
        self.assertEqual(selected[dubai]["changeBasis"], "reported")
        self.assertTrue(selected[adx]["carried"])
        self.assertEqual(selected[adx]["session"], "2026-12-11")

    def test_incomplete_early_refresh_retries_after_release_until_complete(self):
        day = "2026-12-15"
        quote = report_quote("MSX 30 Index", "2026-12-13", 4094.21, "-0.1")
        class Clock(datetime):
            hour_now = 6

            @classmethod
            def now(cls, zone):
                return cls(2026, 12, 15, cls.hour_now, 2, tzinfo=zone)

        with tempfile.TemporaryDirectory() as folder:
            store = Path(folder) / "market-closes.json"
            with patch.object(closes, "STORE", store), patch.object(closes, "datetime", Clock), \
                 patch.object(closes, "report_quotes", return_value=[quote]) as fetch:
                closes.refresh(day)
                self.assertEqual(json.loads(store.read_text())[day]["availableAt"], day + "T07:00:00+03:00")
                closes.refresh(day)
                fetch.assert_called_once()
                Clock.hour_now = 9
                closes.refresh(day)
                closes.refresh(day)
                self.assertEqual(fetch.call_count, 2)
                self.assertEqual(json.loads(store.read_text())[day]["retryUntil"], "2026-12-16T00:00:00+03:00")
                Clock.hour_now = 10
                fetch.return_value = [report_quote(name, "2026-12-14", 120, "1.2") for name in closes.NAMES]
                self.assertEqual(len(closes.refresh(day)), 8)
                self.assertIsNone(json.loads(store.read_text())[day]["retryUntil"])
                Clock.hour_now = 11
                closes.refresh(day)
                self.assertEqual(fetch.call_count, 3)

    def test_late_cached_issue_repairs_legacy_snapshot_without_network(self):
        day = "2026-12-16"
        stale = [report_quote(name, "2026-12-14", 100, "0.0") for name in closes.NAMES]
        fresh = [report_quote(name, "2026-12-15", 100.45, "0.5") for name in closes.NAMES]
        previous = dict(date=day, version=3, checkedAt=day+"T07:55:00+03:00", retryUntil=None,
                        quotes=stale, source=closes.INDEX)
        class Clock(datetime):
            @classmethod
            def now(cls, zone):
                return cls(2026, 12, 16, 10, 15, tzinfo=zone)

        with tempfile.TemporaryDirectory() as folder:
            store = Path(folder) / "market-closes.json"
            store.write_text(json.dumps({day: previous}))
            source = "https://www.kamcoinvest.com/node/43466"
            pdf = cache_issue(store, day, b"issue", source)
            with patch.object(closes, "STORE", store), patch.object(closes, "datetime", Clock), \
                 patch.object(closes, "parse_report", return_value=(day, fresh)), \
                 patch.object(closes, "publisher_quotes", return_value=[]) as network:
                rows = closes.refresh(day)
                network.assert_not_called()
                self.assertEqual(len(rows), 8)
                self.assertTrue(all(q["source"] == source and not q["carried"] for q in rows))
                self.assertEqual(rows[0]["change"], "0.45")
                self.assertIsNone(json.loads(store.read_text())[day]["retryUntil"])
                pdf.write_bytes(b"corrupt")
                with self.assertLogs(level="ERROR"):
                    self.assertEqual(closes.report_quotes(day), [])
                network.assert_called_once_with(day)

    def test_older_verified_issues_recover_during_outage_without_redating(self):
        day = "2026-12-20"
        name = "Kuwait All Share Index"
        source = "https://www.kamcoinvest.com/node/43473"
        issues = {
            b"baseline": ("2026-12-16", [report_quote(name, "2026-12-15", 100, "0.0")]),
            b"listing": ("2026-12-17", [report_quote(name, "2026-12-16", 100.45, "0.5")]),
        }
        with tempfile.TemporaryDirectory() as folder:
            store = Path(folder) / "market-closes.json"
            cache_issue(store, "2026-12-16", b"baseline")
            cache_issue(store, "2026-12-17", b"local")
            cache_issue(store, "2026-12-17", b"listing", source)
            cache_issue(store, "2026-12-21", b"future")
            with patch.object(closes, "STORE", store), \
                 patch.object(closes, "parse_report", side_effect=issues.__getitem__) as parse, \
                 patch.object(closes, "publisher_quotes", side_effect=ValueError("robots.txt HTTP 403")) as fetch, \
                 self.assertLogs(level="WARNING") as logs:
                [quote] = closes.refresh(day)
            fetch.assert_called_once_with(day)
            self.assertIn("robots.txt HTTP 403", logs.output[0])
            self.assertEqual(parse.call_count, 2)
            self.assertTrue(quote["carried"])
            self.assertEqual((quote["source"], quote["session"], quote["change"]), (source, "2026-12-16", "0.45"))

    def test_local_import_bypasses_retry_delay_without_contacting_any_source(self):
        day = "2026-12-20"
        checked = day + "T06:04:00+03:00"
        name = "Kuwait All Share Index"
        old = report_quote(name, "2026-12-16", 100, "0.0")
        newer = report_quote("MSX 30 Index", "2026-12-17", 200, "0.0")
        previous = dict(date=day, version=3, checkedAt=checked, quotes=[old, newer], source=closes.INDEX)
        fresh = [report_quote(name, "2026-12-17", 101.24, "1.2"), report_quote("MSX 30 Index", "2026-12-16", 198, "0.3")]

        class Clock(datetime):
            @classmethod
            def now(cls, zone):
                return cls(2026, 12, 20, 6, 5, tzinfo=zone)

        with tempfile.TemporaryDirectory() as folder:
            store = Path(folder) / "market-closes.json"
            store.write_text(json.dumps({day: previous}))
            pdf = cache_issue(store, day, b"local")
            register = store.parent / "register.json"
            register.write_text(json.dumps({"news_edition": {"market_closes": {"enabled": True, "public_daily_feeds": [{}]}}}))
            with patch.object(closes, "STORE", store), patch.object(closes, "REGISTER", register), \
                 patch.object(closes, "datetime", Clock), patch.object(closes, "parse_report", return_value=(day, fresh)), \
                 patch.object(closes, "publisher_quotes") as network, patch.object(closes, "online_quotes") as feed:
                kw, oman = closes.refresh(day, cache_only=True)
            network.assert_not_called()
            feed.assert_not_called()
            self.assertEqual((kw["session"], kw["change"], kw["source"]), ("2026-12-17", "1.24", "/report-files/" + pdf.stem[:24]))
            self.assertEqual((oman["session"], oman["level"]), ("2026-12-17", 200))
            snapshot = json.loads(store.read_text())[day]
            self.assertEqual(snapshot["availableAt"], day + "T07:00:00+03:00")
            self.assertEqual(snapshot["checkedAt"], checked)
            self.assertIsNotNone(snapshot["retryUntil"])
