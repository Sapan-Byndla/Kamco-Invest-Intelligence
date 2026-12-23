"""Offline checks for the performance table and its morning report-series trigger."""
import hashlib
import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import market_performance as perf
import research_reports as reports


NOW = datetime(2026, 12, 17, 6, tzinfo=reports.ZONE)
DAY = NOW.date().isoformat()
RAW = b"%PDF-synthetic"
SHA = hashlib.sha256(RAW).hexdigest()


def cover():
    # Prior-year performance is deliberately unlike either of the two requested returns.
    lines = ["MENA Markets Daily Report", "Country Benchmark Index Value DTD\nChange YTD %\n2026 2025 % Change"]
    for label in perf.COVER.values():
        if label == "Kuwait Premier Market Index":
            lines.append("In this Report… Kuwait Premier Market Index ▼ 8,200.20 (0.0%) (12.4%) 95.8%")
        elif label == "China SSE Composite Index":
            lines.append("China SSE Composite Index ▲ 3,800.71 1.4% 1,070.9% (9.8%)")
        else:
            lines.append(f"{label} ▲ 123.45 0.7% 3.4% 99.9%")
    return "\n".join(lines + ["December 17, 2026"])


def venue_page(venue, unit, session=16):
    return (f"{venue} Daily Report December {session}, 2026\n"
            "Trading Indicators Today's DTD DTD Average Daily\n"
            "Value Chg % Chg YTD-26 YTD-25\n"
            "Volume ('000 Shares) 123 456 0.5% 789 654\n"
            f"Value Traded ({unit}) 1,200.5 1,098.0 1,070.9% 2,001.3 9,999.9")


def listing(key, language="En", day=DAY):
    return (f'<div class="views-row"><time datetime="{day}"></time><div class="views-field-title">'
            f'<a href="/node/{key}">MENA Markets Daily Report - {language}</a></div></div>').encode()


class PerformanceParserTests(unittest.TestCase):
    def test_cover_uses_printed_dtd_and_current_ytd_including_signed_zero(self):
        rows = {r["key"]: r for r in perf.cover_rows(cover(), DAY)}
        self.assertEqual((rows["kw-premier"]["dtd"], rows["kw-premier"]["ytd"]), ("-0.0", "-12.4"))
        self.assertEqual((rows["cn"]["dtd"], rows["cn"]["ytd"]), ("1.4", "1070.9"))
        self.assertEqual(rows["kwd-usd"]["ytd"], "3.4")

    def test_cover_rejects_wrong_date_wrong_schema_missing_or_ambiguous_rows(self):
        valid = cover()
        for bad in (valid.replace("December 17", "December 16"), valid.replace("DTD", "MTD"),
                    valid.replace("YTD %\n2026", "YTD %\n2025"), valid.replace("Kuwait Premier", "Other"),
                    valid + "\nKuwait Premier Market Index 123.4 1% 2% 3%"):
            with self.subTest(change=bad[:130]), self.assertRaises(ValueError):
                perf.cover_rows(bad, DAY)

    def test_venue_heading_controls_page_and_date_even_if_an_exchange_is_missing(self):
        pages = [(1, cover()), (2, venue_page("Bahrain Bourse", "BHD '000", 15)),
                 (4, venue_page("Boursa Kuwait", "KWD Mn").replace("YTD-26 YTD-25", "YTD 2026 YTD 2025")),
                 (6, venue_page("Saudi Tadawul", "SAR Mn")), (7, venue_page("Saudi Tadawul", "SAR Mn"))]
        with patch.object(perf, "pdfium_pages", return_value=pages), self.assertLogs(level="WARNING"):
            rows = {r["key"]: r for r in perf.parse_performance(RAW, DAY)}
        kw, bh = rows["kw-premier"], rows["bh"]
        self.assertEqual((kw["page"], kw["session"], kw["unit"]), (4, "2026-12-16", "KWD Mn"))
        self.assertEqual((kw["traded"], kw["averageTraded"]), ("1,200.5", "2,001.3"))
        self.assertEqual((bh["page"], bh["session"], bh["unit"]), (2, "2026-12-15", "BHD '000"))
        self.assertEqual((bh["traded"], bh["averageTraded"]), ("1,200.5", "2,001.3"))
        for key in ("kw-main50", "kw-main", "kw-all", "sa", "dfm", "us"):
            self.assertNotIn("traded", rows[key])
            self.assertEqual(rows[key]["dtd"], "0.7")

    def test_thousands_supports_printed_currency_aliases_and_either_unit_order(self):
        for venue, unit, code in [("Amman Stock Exchange", "JD ’000", "JOD"),
                                  ("Tunisia Stock Exchange", "'000 DT", "TND")]:
            with self.subTest(unit=unit):
                row = perf.turnover(venue_page(venue, unit), venue, code, DAY)
                self.assertEqual((row["unit"], row["averageTraded"]), (unit.replace("’", "'"), "2,001.3"))

    def test_rejects_future_session_bad_units_and_ambiguous_or_reversed_columns(self):
        page = venue_page("Saudi Tadawul", "SAR Mn")
        for bad in (page.replace("December 16", "December 18"), page.replace("SAR", "AED"),
                    page.replace("Mn", "Bn"), page.replace("SAR", "Mn"),
                    page.replace("YTD-26 YTD-25", "YTD-25 YTD-26"),
                    page + "\n" + page.splitlines()[-1]):
            with self.subTest(page=bad), self.assertRaises(ValueError):
                perf.turnover(bad, "Saudi Tadawul", "SAR", DAY)

    def test_usd_turnover_keeps_report_precision(self):
        page = venue_page("Nasdaq Dubai", "USD Mn").replace("1,200.5", "0.100").replace("2,001.3", "0.1")
        row = perf.turnover(page, "Nasdaq Dubai", "USD", DAY)
        self.assertEqual((row["unit"], row["traded"], row["averageTraded"]), ("USD Mn", "0.100", "0.1"))


class PerformancePipelineTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(reports, "DATA", Path(tmp)))
        self.db = self.enterContext(closing(reports.connect()))
        self.issue = dict(id="44", day=DAY, sha=SHA)
        self.path = reports.local_pdf(SHA)
        reports.save_pdf(RAW, SHA)

    def test_unverified_document_cannot_replace_an_existing_table(self):
        with patch.object(perf, "pdfium_pages", return_value=[(1, cover())]) as pages, \
                self.assertLogs(level="WARNING"):
            perf.stage(self.db, self.issue, self.path)
            for changed in (dict(sha="0" * 64), dict(day="2026-12-16")):
                with self.assertRaises(ValueError):
                    perf.stage(self.db, self.issue | changed, self.path)
            self.assertEqual(pages.call_count, 2)  # Failed fingerprint never reaches the parser.
        saved = self.db.execute("SELECT day,sha FROM market_performance").fetchone()
        self.assertEqual(tuple(saved), (DAY, SHA))

    def test_converted_cache_is_replaced_from_pdf_without_network_or_estimates(self):
        with self.db:
            self.db.execute("INSERT INTO market_performance VALUES (?,?,?,?,?,?)",
                            ("44", DAY, SHA, 1, '[{"key":"kw-premier","usdMn":"999"}]', NOW.timestamp()+3600))
        pages = [(1, cover()), (2, venue_page("Boursa Kuwait", "KWD Mn"))]
        with patch.object(perf, "pdfium_pages", return_value=pages) as parse, \
                patch.object(reports.Client, "retrieve", side_effect=AssertionError("No network")), \
                self.assertLogs(level="WARNING"):
            rows = perf.stage(self.db, self.issue, self.path)
            self.assertIsNone(perf.stage(self.db, self.issue, self.path))
            parse.assert_called_once_with(RAW)
        saved = self.db.execute("SELECT version,payload,retry FROM market_performance").fetchone()
        self.assertEqual((saved["version"], json.loads(saved["payload"]), saved["retry"]), (perf.VERSION, rows, 0))
        self.assertEqual(rows[0], dict(key="kw-premier", dtd="-0.0", ytd="-12.4", page=2,
                                      session="2026-12-16", unit="KWD Mn", traded="1,200.5", averageTraded="2,001.3"))
        self.assertEqual(rows[4], dict(key="sa", dtd="0.7", ytd="3.4"))

    def test_late_english_issue_is_repolled_then_staged_once_available(self):
        # Exercise due-series selection in the real one-shot entry point with no network or AI.
        client = Mock()
        yesterday = listing(40, day="2026-12-16")
        arabic = listing(41, "Ar")
        english = listing(44)
        client.retrieve.side_effect = [yesterday, yesterday, arabic, arabic, arabic + english, arabic]
        with patch.object(reports, "SERIES", [perf.SERIES_ID]), patch.object(reports, "Client", return_value=client), \
                patch.object(reports, "datetime", wraps=datetime) as clock, patch.object(reports, "work"), \
                patch.object(reports, "prepare_performance", return_value=None):
            for minute, calls in [(0, 2), (9, 2), (10, 4), (20, 6), (40, 6)]:
                clock.now.return_value = NOW + timedelta(minutes=minute)
                reports.run()
                self.assertEqual(client.retrieve.call_count, calls)
        self.assertEqual(self.db.execute("SELECT retry FROM series_checks").fetchone()[0], 0)
        with self.db:
            self.db.execute("UPDATE reports SET sha=? WHERE id='44'", (SHA,))
        with patch.object(perf, "stage") as stage:
            reports.prepare_performance(self.db, client, NOW + timedelta(minutes=40))
            stage.assert_called_once()
            self.assertEqual(stage.call_args.args[1]["id"], "44")
            self.assertEqual(stage.call_args.args[2], self.path)
