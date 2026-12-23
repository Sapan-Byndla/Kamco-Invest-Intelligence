import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import research_reports as reports
from report_summary import daily_rows, narrative_facts, summarize


class ResearchTests(unittest.TestCase):
    def test_original_language_and_source(self):
        body = b'<div class="views-row"><time datetime="2026-12-15T12:00:00Z"></time><div class="views-field-title"><a href="/node/44" hreflang="en">Kuwait Market Daily Report - Ar</a></div></div><li class="pager__item--last"><a href="?page=3">last</a></li>'
        items = reports.parse_listing(body)
        self.assertEqual((items[0][0],items[0][-1]),("44","ar"))
        with self.assertRaises(ValueError):
            reports.pdf_link(b'<a href="https://wrong.example/research/pdf/example.pdf">PDF</a>',items[0][1])
        with tempfile.TemporaryDirectory() as tmp, patch.object(reports,"DATA",Path(tmp)):
            db=reports.connect()
            try:
                now=datetime(2026,12,15,6,0,tzinfo=reports.ZONE)
                client=Mock()
                client.retrieve.return_value=body
                reports.collect_series(db,client,457,now)
                reports.collect_series(db,client,457,now)
                self.assertEqual(db.execute("SELECT count(*) FROM reports").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT available FROM reports").fetchone()[0],"2026-12-15T07:00:00+03:00")
            finally:
                db.close()

    def test_series_keeps_newest_date_and_language_variants_through_release(self):
        def listing(items):
            return "".join(f'<div class="views-row"><time datetime="{day}"></time><div class="views-field views-field-title"><span><a href="/node/{key}">{title}</a></span></div></div>'
                           for key,title,day in items).encode()
        self.assertEqual((len(reports.CATALOG),len(set(reports.SERIES))),(7,18))
        with tempfile.TemporaryDirectory() as tmp, patch.object(reports,"DATA",Path(tmp)), reports.closing(reports.connect()) as db:
            client = Mock()
            now = datetime(2026,12,14,6,tzinfo=reports.ZONE)
            client.retrieve.return_value = listing([(12,"Kuwait - En","2026-12-13")])
            reports.collect_series(db,client,457,now)
            tomorrow = now + reports.timedelta(days=1)
            client.retrieve.return_value = listing([(13,"Kuwait - En","2026-12-14"),(12,"Kuwait - En","2026-12-13")])
            latest = reports.parse_listing(listing([(14,"Kuwait - Ar","2026-12-14"),(55,"Other - Ar","2026-12-14")]))
            reports.collect_series(db,client,457,tomorrow,latest)
            before = db.execute("SELECT id FROM series_issues WHERE visible<=?",(tomorrow.isoformat(),)).fetchall()
            self.assertEqual([item[0] for item in before],["12"])
            self.assertEqual({r[0] for r in db.execute("SELECT id FROM series_issues")},{"12","13","14"})
            client.retrieve.return_value = b'<div class="view-empty">No results found.</div>'
            reports.collect_series(db,client,470,tomorrow)
            self.assertEqual(db.execute("SELECT empty FROM series_checks WHERE series=470").fetchone()[0],1)
            with self.assertRaises(ValueError):
                reports.parse_listing(b"<p>Unavailable</p>")

    def test_inbox_daily_rows_use_printed_dtd(self):
        page=Mock()
        page.extract_text.return_value = ("All Share Market Index 100.0 ▲ 0.1% 20% 30%\n"
                                        "Energy 125.0 ▼ (1.2%) 15% 30%\nBanks 250.0 ▲ 1.8% 16% 40%")
        rows = daily_rows(page, "Kuwait Market Daily Report - En", "en")
        self.assertEqual([str(row[2]) for row in rows], ["0.1", "-1.2", "1.8"])

    def test_narrative_model_cannot_invent_page_references(self):
        facts = [{"text": f"Research finding {n}", "page": n} for n in (2, 5, 7)]
        model=Mock(return_value={"choices":[{"message":{"content":json.dumps({"picks":[2,3,1]})}}]})
        with patch("report_summary.narrative_facts", return_value=facts):
            findings = summarize(None, "Equity Research", "en", model)
            self.assertEqual([f["page"] for f in findings], [5, 7, 2])
            model.return_value={"choices":[{"message":{"content":'{"picks":[100,2,3]}'}}]}
            with self.assertRaises(ValueError):
                summarize(None, "Equity Research", "en", model)

    def test_monthly_databank_uses_only_regional_monthly_column(self):
        page = Mock()
        page.extract_text.return_value = ("MENA Markets\nIndex A 120.0 1.5% (4.2%) 7.0%\nIndex B 10.1 (3.2%) 6.0% 1.0%\n"
                                        "Index C 3,000.0 0.0% 1.0% 4.0%\nEmerging Markets\nIndex D 1.0 99.9% 5.0% 6.0%")
        findings = summarize(Mock(pages=[page]),"MENA Markets Monthly Databank","en",None)
        self.assertIn("1 rose, 1 fell and 1 was flat",findings[0]["text"])
        self.assertIn("-3.2% to 1.5%",findings[1]["text"])
        self.assertIn("2 of the 3",findings[2]["text"])
        page.extract_text.return_value = "Disclaimer with a selection of generic sentences."
        self.assertEqual(summarize(Mock(pages=[page]),"MENA Markets Monthly Databank","en",None),[])

    def test_chartbook_does_not_confuse_mtd_and_ytd(self):
        text = ("MENA & Emerging Market Index Performance\nIndex Close MTD 2026 Chg %\n"
                "MENA Bonds & Sukuk 149.24 -0.50% 3.22% 1.23% 0.01%")
        with patch("report_summary.pdfium_pages",return_value=[(4,text)]):
            findings = summarize(None,"Fixed Income Monthly Chartbook","en",None,path="test.pdf")
        self.assertEqual(findings,[{"page":4,"text":"The MENA Bonds & Sukuk index fell 0.50% over the month, closing at 149.24."}])

    def test_failure_to_read_text_keeps_summary_for_review(self):
        reader=Mock(pages=[Mock(extract_text=Mock(return_value=""))])
        self.assertEqual(summarize(reader,"Equity research","en",Mock()),[])

    def test_damaged_arabic_font_preserves_only_qualitative_passages(self):
        page = Mock()
        page.extract_text.return_value = ("ارتفع عدد المسافرين في عام 4..1 بحسب تقرير سوق الطيران.\n\n"
                                          "كما يقدم التقرير تحليلا مفصلا عن الأداء والوضع المالي لكل من شركة الجزيرة للطيران وشركة العربية للطيران0\n")
        facts = narrative_facts(Mock(pages=[page]))
        self.assertEqual(len(facts),1)
        self.assertIn("شركة الجزيرة للطيران",facts[0]["text"])
        self.assertNotRegex(facts[0]["text"],r"\d")
