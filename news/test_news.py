"""Regression checks for the restricted fields and the exchange's fragment-based article IDs."""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from lxml import etree
import sources


class CollectorTests(unittest.TestCase):
    def test_boursa_keeps_distinct_fragment_links_and_writes_own_labels(self):
        source = {"id": "boursa-disclosures", "publisher": "Boursa Kuwait"}
        feed = etree.fromstring(b"<channel/>")
        for key in ("1234", "5678"):
            item = etree.SubElement(feed, "item")
            for tag, value in {
                "title": "TEST - Subsidiary obtains credit facilities",
                "link": "https://www.boursakuwait.com.kw/en/news/view#" + key,
                "pubDate": "Thu, 10 Dec 2026 08:00:01 +0300",
            }.items():
                etree.SubElement(item, tag).text = value
        first, second = sources.exchange(source, feed)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(first["title"], "Credit financing disclosure · TEST")

    def test_photo_credit_and_binary_validation(self):
        raw = io.BytesIO()
        Image.new("RGB", (80, 40)).save(raw, "PNG")

        class Client:
            def retrieve(self, url, limit):
                self.url = url
                return raw.getvalue()

        client = Client()

        def figure(credit, path="/news/site-photo.png"):
            return sources.parse_html(
                f'<main><figure><img src="{path}"><figcaption>{credit}</figcaption></figure></main>'.encode()
            )

        source = {"evidence": ["https://www.stats.gov.sa/en/use-policy"]}
        with tempfile.TemporaryDirectory() as tmp, patch.object(sources, "ROOT", Path(tmp)):
            (Path(tmp) / "web/data").mkdir(parents=True)
            for credit, path in [
                ("Photo: Third-party agency", "/news/story.png"),
                ("Photo: GASTAT", "/logo.png"),
            ]:
                self.assertIsNone(
                    sources.licensed_image(
                        source, client, figure(credit, path), "https://www.stats.gov.sa/en/test"
                    )
                )
            self.assertFalse(hasattr(client, "url"))
            asset = sources.licensed_image(
                source, client, figure("Photo: GASTAT"), "https://www.stats.gov.sa/en/test"
            )
            self.assertEqual(asset["credit"], "Photo: GASTAT")
            self.assertEqual(
                (Path(tmp) / "web/data/media" / Path(asset["src"]).name).read_bytes(),
                raw.getvalue(),
            )




class FullRegisterTests(unittest.TestCase):
    def test_original_languages_and_encoded_headline(self):
        from collect import accepted

        row = {"title": "&amp;#039;Cars and Coffee&amp;#039; testimony to vibrant US-Kuwait bonds"}
        self.assertTrue(accepted(row))
        self.assertEqual(row["language"], "en")
        self.assertEqual(row["title"], "‘Cars and Coffee’ testimony to vibrant US-Kuwait bonds")
        self.assertTrue(accepted(row))
        for title, tag, expected in [
            ("البنك المركزي يعلن نتائج اجتماعه بشأن أسعار الفائدة", "ar", True),
            ("Kuwait's central bank announces its latest interest rate decision", "en", True),
            ("Kuwait's central bank announces its latest interest rate decision", "", False),
            ("La banque centrale annonce une nouvelle décision sur les taux d’intérêt", "en", False),
            ("El banco central anuncia una nueva decisión sobre los tipos de interés", "", False),
            ("The central bank reports its annual results", "de", False),
        ]:
            with self.subTest(title=title):
                row = {"title": title, "declaredLanguage": tag}
                self.assertEqual(accepted(row), expected)
                self.assertEqual(row["title"], title)

    def test_half_open_kuwait_window_and_date_only(self):
        from datetime import datetime
        from placement import fits

        start = datetime.fromisoformat("2026-12-09T07:00:00+03:00")
        end = datetime.fromisoformat("2026-12-10T07:00:00+03:00")
        for issued, date_only, expected in [
            ("2026-12-09T04:00:00Z", False, True),
            ("2026-12-10T03:59:59Z", False, True),
            ("2026-12-10T04:00:00Z", False, False),
            ("2026-12-09T23:59:59+03:00", True, False),
        ]:
            self.assertEqual(fits({"issued": issued, "dateOnly": date_only}, start, end), expected)

    def test_atom_original_timestamp_and_credited_link_only(self):
        from listings import feed_entries

        source = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Market decision</title><published>2026-12-09T10:00:00Z</published><updated>2026-12-10T12:00:00Z</updated><link href="/article?utm_source=rss"/><content>Body</content></entry></feed>'
        (row,) = feed_entries(source, "https://publisher.example/feed", {"publisher.example"})
        self.assertEqual(row.url, "https://publisher.example/article")
        self.assertEqual(row.date, "2026-12-09T10:00:00Z")
        self.assertNotIn("Body", str(row))

    def test_domestic_publisher_does_not_make_an_unrelated_foreign_story_domestic(self):
        from listings import classify
        source={"allocation_market":"AE","source_type":"press"}
        markets,_,_=classify("US stocks end the day lower","",source)
        self.assertEqual(markets,["US"])
        self.assertEqual(classify("Indian stocks end the day lower","",source)[0],["GL"])
        self.assertEqual(classify("Emirates opens a new airport terminal","",source)[0],["AE"])

    def test_fed_wire_headline_and_decision_share_one_event(self):
        from placement import event_key
        base={"issued":"2026-12-09T19:00:00+00:00","id":"1"}
        original=dict(base,title="Federal Reserve raises its policy rate by 25 basis points",source="federal-reserve")
        coverage=dict(base,title="Fed raises rates by 25 basis points",source="press")
        separate=dict(base,title="Qatar Central Bank increases interest rates",source="qatar-news")
        self.assertEqual(event_key(original),event_key(coverage))
        self.assertNotEqual(event_key(original),event_key(separate))


if __name__ == "__main__":
    unittest.main()
