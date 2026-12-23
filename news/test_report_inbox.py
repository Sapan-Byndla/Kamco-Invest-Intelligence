"""Offline report inbox checks with small generated PDFs and temporary storage."""
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

import report_inbox as inbox
import research_reports as reports

NOW = datetime(2026, 12, 20, 6, 15, tzinfo=reports.ZONE)
COVER = ("MENA Markets Daily Report December 17, 2026\nresearch@kamcoinvest.com\n"
         "Index Value DTD Change YTD % 2026\n" +
         "\n".join(f"{name} 100.00 1.0% 2.5%" for name in inbox.market_performance.COVER.values()))
DETAIL = "Boursa Kuwait Daily Report December 16, 2026"


def pdf(*pages):
    """Exercise both actual PDF parsers without relying on a local research archive."""
    writer = PdfWriter()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    for text in pages:
        page = writer.add_blank_page(900, 1100)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        lines = "".join(f"({line}) Tj T* " for line in text.splitlines())
        stream.set_data(f"BT /F1 12 Tf 18 TL 25 1050 Td {lines} ET".encode())
        page.replace_contents(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class ReportInboxTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(reports, "DATA", self.data))
        self.db = self.enterContext(closing(reports.connect()))
        self.folder = self.data / "inbox"
        self.assertEqual(self.ingest(), 0)

    def ingest(self):
        return inbox.ingest(self.db, self.data, NOW)

    def test_cover_determines_date_edition_and_visibility_and_duplicate_is_skipped(self):
        raw = pdf(COVER, DETAIL)
        original = self.folder / "Kuwait 2026-12-20.PDF"
        original.write_bytes(raw)
        (self.folder / "duplicate.pdf").write_bytes(raw)
        self.assertEqual(self.ingest(), 1)
        self.assertEqual(self.ingest(), 0)
        self.assertEqual(original.read_bytes(), raw)
        row, = self.db.execute("SELECT * FROM reports JOIN series_issues USING(id)").fetchall()
        sha = hashlib.sha256(raw).hexdigest()
        self.assertEqual((row["series"], row["day"], row["language"], row["pages"]),
                         (456, "2026-12-17", "en", 2))
        self.assertEqual((row["sha"], row["source"], row["pdf"]),
                         (sha, "inbox:" + sha, "/report-files/" + sha[:24]))
        self.assertEqual(row["available"], "2026-12-20T07:00:00+03:00")
        self.assertEqual(row["visible"], row["available"])
        self.assertEqual(row["wanted"], 1)
        self.assertEqual(reports.local_pdf(sha).read_bytes(), raw)
        with self.assertLogs(level="WARNING"):  # Only one venue detail page is in this fixture.
            rows = inbox.market_performance.stage(self.db, row, reports.local_pdf(sha))
        self.assertEqual(len(rows), 25)

    def test_existing_web_pdf_has_priority_and_can_be_restored_by_hash(self):
        raw = pdf(COVER, DETAIL)
        sha = hashlib.sha256(raw).hexdigest()
        with self.db:
            self.db.execute("""INSERT INTO reports(id,source,title,day,language,available,sha)
                             VALUES('44','https://www.kamcoinvest.com/node/44',?,'2026-12-17','en',?,?)""",
                            (inbox.MENA, NOW.isoformat(), sha))
            self.db.execute("INSERT INTO series_issues VALUES(456,'44',?,0)", (NOW.isoformat(),))
        (self.folder / "copy.pdf").write_bytes(raw)
        self.assertEqual(self.ingest(), 0)
        self.assertEqual(reports.local_pdf(sha).read_bytes(), raw)
        (self.folder / "other.pdf").write_bytes(pdf(COVER.replace("100.00", "101.00"), DETAIL))
        with self.assertLogs(level="WARNING"):
            self.assertEqual(self.ingest(), 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM reports").fetchone()[0], 1)

    def test_kuwait_requires_matching_premier_market_page(self):
        first = DETAIL + "\nSource: Boursa Kuwait, Kamco Invest Research"
        second = "Boursa Kuwait - Premier Market December 16, 2026"
        (self.folder / "kuwait.pdf").write_bytes(pdf(first, second))
        (self.folder / "wrong.pdf").write_bytes(pdf(first, second.replace("16", "15")))
        with patch.object(inbox, "daily_rows", return_value=[("All Share Market Index", "100", 1)]), \
                self.assertLogs(level="WARNING"):
            self.assertEqual(self.ingest(), 1)
        row, = self.db.execute("SELECT series,day FROM reports JOIN series_issues USING(id)").fetchall()
        self.assertEqual(tuple(row), (457, "2026-12-16"))

    def test_invalid_future_ambiguous_or_incomplete_cover_is_never_registered(self):
        files = [b"Not a PDF", pdf(COVER, DETAIL)[:-25], pdf(COVER.replace("17,", "23,"), DETAIL),
                 pdf(COVER + "\nDecember 16, 2026", DETAIL), pdf(COVER.replace("MASI", "OTHER"), DETAIL),
                 pdf(COVER.replace("MENA Markets", "Other"), DETAIL), pdf(COVER, "No dated venues")]
        for i, raw in enumerate(files):
            (self.folder / f"{i}.pdf").write_bytes(raw)
        with self.assertLogs(level="WARNING"):
            self.assertEqual(self.ingest(), 0)
        self.assertFalse((self.data / "pdf").exists())
        self.assertEqual(self.db.execute("SELECT count(*) FROM reports").fetchone()[0], 0)

    def test_refuses_oversized_files_and_links_to_files_or_folders(self):
        source = self.data / "outside.pdf"
        source.write_bytes(pdf(COVER, DETAIL))
        link = self.folder / "link.pdf"
        link.symlink_to(source)
        self.assertEqual(self.ingest(), 0)
        link.unlink()
        (self.folder / "oversized.pdf").write_bytes(source.read_bytes())
        with patch.object(inbox, "MAX_BYTES", 128), self.assertLogs(level="WARNING"):
            self.assertEqual(self.ingest(), 0)
        self.folder.rename(self.data / "original")
        self.folder.symlink_to(self.data / "original", target_is_directory=True)
        with self.assertLogs(level="WARNING"):
            self.assertEqual(self.ingest(), 0)

    def test_verified_metadata_completes_an_existing_pending_node(self):
        raw = pdf(COVER, DETAIL)
        sha = hashlib.sha256(raw).hexdigest()
        source = "https://www.kamcoinvest.com/node/44"
        link = inbox.PDF_BASE + "MENA%20Markets%20Daily%20Report%2016-Dec-2026_En_.pdf"
        with self.db:
            self.db.execute("""INSERT INTO reports(id,source,title,day,language,available,wanted,error,retry)
                             VALUES('44',?,?,'2026-12-17','en',?,2,'network error',9999999999)""",
                            (source, inbox.MENA, NOW.isoformat()))
            self.db.execute("INSERT INTO series_issues VALUES(456,'44',?,0)", (NOW.isoformat(),))
        (self.folder / "issue.json").write_text(json.dumps(dict(sha256=sha, source=source, pdf=link)))
        (self.folder / "issue.pdf").write_bytes(raw)
        self.assertEqual(self.ingest(), 1)
        self.assertEqual(self.ingest(), 0)
        row, = self.db.execute("SELECT id,source,pdf,sha,wanted,error,retry FROM reports").fetchall()
        self.assertEqual(tuple(row), ("44", source, link, sha, 2, None, 0))
        self.assertEqual(reports.local_pdf(sha).read_bytes(), raw)

    def test_invalid_metadata_does_not_fall_back_to_local_registration(self):
        raw = pdf(COVER, DETAIL)
        source = "https://www.kamcoinvest.com/node/44"
        valid = dict(sha256=hashlib.sha256(raw).hexdigest(), source=source, pdf=inbox.PDF_BASE + "report.pdf")
        with self.db:
            self.db.execute("""INSERT INTO reports(id,source,title,day,language,available)
                             VALUES('44',?,?,'2026-12-16','en',?)""", (source, inbox.MENA, NOW.isoformat()))
        for i, change in enumerate([{}, dict(sha256="0"*64), dict(source=source+"?query"),
                                    dict(source="https://www.kamcoinvest.com.example/node/1"),
                                    dict(pdf="https://example.com/other.pdf"),
                                    dict(pdf=inbox.PDF_BASE+"other%2f..%2fdoc.pdf"),
                                    dict(pdf=inbox.PDF_BASE+"other%252fdoc.pdf"),
                                    dict(pdf=inbox.PDF_BASE+"other_Ar.pdf"), dict(extra="unsafe")]):
            (self.folder / f"{i}.pdf").write_bytes(raw)
            (self.folder / f"{i}.json").write_text(json.dumps(valid | change))
        (self.folder / "link.pdf").write_bytes(raw)
        (self.folder / "link.json").symlink_to(self.folder / "0.json")
        with self.assertLogs(level="WARNING"):
            self.assertEqual(self.ingest(), 0)
        self.assertFalse((self.data / "pdf").exists())
        self.assertEqual(self.db.execute("SELECT sha FROM reports").fetchall()[0][0], None)

    def test_arabic_covers_require_unique_dates_matching_detail_and_benchmarks(self):
        raw = pdf(COVER, DETAIL)
        mena = ("التقرير اليومي لأسواق الشرق الأوسط وشمال أفريقيا\n"
                "20 ديسمبر 2026\nresearch@kamcoinvest.com")
        kuwait = "التقرير اليومي لبورصة الكويت\nبحوث كامكو إنفست\n\x05 17 د\tسم\x06 2026"
        detail = "مكونات السوق الأول\nالسوق الأول \x05 17 د\tسم\x06 2026"

        def identify(cover, page, names):
            pages = ((i, text) for i, text in enumerate([cover, page], 1))
            with patch.object(inbox, "pdfium_pages", return_value=pages), \
                    patch.object(inbox, "daily_rows", return_value=[(name, "100", 1) for name in names]):
                return inbox._identify(raw, NOW.date())

        self.assertEqual(identify(mena, "", inbox.AR_INDICES), (456, inbox.MENA, "ar", "2026-12-20", 2))
        self.assertEqual(identify(kuwait, detail, inbox.AR_SECTORS), (457, inbox.KUWAIT, "ar", "2026-12-17", 2))
        for cover, page, names in [(mena, "", inbox.AR_INDICES[:-1]),
                                   (mena.replace("20 ", "21 "), "", inbox.AR_INDICES),
                                   (mena + "\n19 ديسمبر 2026", "", inbox.AR_INDICES),
                                   (kuwait, detail.replace("17 ", "16 "), inbox.AR_SECTORS),
                                   (kuwait, detail, inbox.AR_SECTORS[:-1])]:
            with self.assertRaises(ValueError):
                identify(cover, page, names)
