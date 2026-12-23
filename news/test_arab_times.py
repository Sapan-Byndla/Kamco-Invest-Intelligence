import base64
from datetime import datetime, timedelta
import io
from pathlib import Path
import tempfile
import unittest

import fixture_register
from unittest.mock import Mock, patch

from PIL import Image

import arab_times
from arab_times_pdf import Line, stories
import group_news as group
import group_photos
from group_publishers import discover, search

BASE = "https://www.arabtimesonline.com"
ISSUE = BASE + "/news/16th-dec-2026-arab-times-kuwait-epaper/"
PDF = BASE + "/arabtimes/uploads/images/2026/12/15/12345.pdf"
TITLE = "Kamco Invest attracts international institutional capital to one of its private equity strategies"
BODY = ("KUWAIT CITY, Dec 15: Kamco Invest announced that international institutional investors "
        "have invested in its strategy. The investment strategy focuses on technology companies "
        "that are growing their operations across the region.")
NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


class ArabTimesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture_register.install(cls)

    def setUp(self):
        self.client = Mock(hosts={arab_times.HOST})
        self.end = datetime(2026, 12, 16, 6, tzinfo=group.ZONE)
        self.start = self.end - timedelta(days=1)
        self.spec = next(p for p in group.settings()["direct_publishers"] if p["id"] == "arab-times")

    def test_regular_stories_search_and_both_issue_slug_formats(self):
        index = f'<sitemapindex xmlns="{NS}"><sitemap><loc>{BASE}/sitemaps/2026/12/sitemap_0.xml?v=1.1</loc></sitemap></sitemapindex>'
        links = [BASE + "/news/15th-dec-113282/", BASE + "/news/kipco-reports-profit/", BASE + "/news/unrelated/"]
        sitemap = f'<urlset xmlns="{NS}">' + ''.join(f'<url><loc>{link}</loc></url>' for link in links) + '</urlset>'
        results = b'''<div class="at-search-widget"><div class="article col-sm-6"><h2 class="article-title">
            <a href="/news/community-program/">Community program</a></h2></div></div>'''
        self.client.retrieve.side_effect = [index.encode(), sitemap.encode(), results]
        urls = discover(self.client, dict(self.spec, search_terms=["Kamco"]), self.start, self.end)
        self.assertCountEqual(urls, [*links[:2], ISSUE, BASE + "/news/community-program/"])

    def test_verified_publication_time_and_early_release(self):
        def html(date):
            return f'''<html><head><meta name="datePublished" content="{date}"></head>
            <body><div class="article-details"><a href="{PDF}">PDF</a></div></body></html>'''.encode()
        posted = "2026-12-15T21:07:00+03:00"
        self.client.retrieve.side_effect = [html(posted), html("2026-12-16T06:01:00+03:00")]
        item = dict(title=TITLE, paragraphs=[BODY], author="", page=9)
        with patch("arab_times.read_pdf", return_value={PDF + "#page=9": item}) as read:
            row, = arab_times.issue_articles(self.client, ISSUE, self.start, self.end)
            self.assertEqual(row["published"], posted)
            self.assertEqual(arab_times.issue_articles(self.client, ISSUE, self.start, self.end), [])
            read.assert_called_once_with(self.client, PDF)
        result = group.article(row, group.settings(), self.start, self.end, 'en')
        self.assertEqual(result["entities"], ["kamco-invest"])
        self.assertEqual(result["url"], PDF + "#page=9")
        self.assertNotEqual(group.url_identity(PDF+"#page=9"), group.url_identity(PDF+"#page=8"))
        self.assertFalse(arab_times.is_paper("https://another.example/article#page=9"))

    def test_missing_partition_issue_variant_and_retry_after_failure(self):
        with patch("group_publishers.Client", return_value=self.client):
            self.client.retrieve.side_effect = [b'<link rel="canonical" href="/search"/>', OSError("timeout")]
            rows, failures = search(self.spec, self.start, self.end, pending=[ISSUE])
        self.assertEqual(rows, [])
        self.assertEqual(failures, {ISSUE: "timeout"})
        self.assertTrue(self.client.retrieve.call_args.args[0].endswith("arab-times-epaper/"))
        with self.assertRaises(ValueError):
            arab_times.read_pdf(self.client, "https://another.example/issue.pdf")

    def test_column_flow_split_headline_soft_hyphen_and_smaller_brief(self):
        def line(x, y, size, text, width=260, font="Helvetica-Light"):
            return Line(x, y, x+width, y+size, size, y, font, text)
        lines = [line(300, 900, 26, "Kamco Invest attracts international institutional"),
                 line(300, 870, 26, "capital to one of its private equity strategies"),
                 line(300, 849, 10, BODY.split("investors")[0]+"inves\x02", 124, "Times-Roman"),
                 line(440, 849, 10, "tors " + BODY.split("institutional investors ")[1], 120, "Times-Roman"),
                 line(20, 849, 10, "Burgan Sports Club won the match.", 248, "Times-Roman"),
                 line(300, 500, 16, "Global central banks"),
                 line(300, 470, 10, "A neighboring story.", 120, "Times-Roman")]
        with patch("arab_times_pdf.page_objects", return_value=(lines, [])):
            item, = stories(None, None)
        self.assertEqual(item["title"], TITLE)
        self.assertEqual(item["paragraphs"], [BODY])

    def test_reader_uses_lead_image_and_rechecks_permissions(self):
        buf = io.BytesIO()
        Image.new("RGB", (200, 190)).save(buf, "JPEG")
        row = dict(url=PDF+"#page=9", title=TITLE, language="en")
        item = dict(title=TITLE, author="", paragraphs=[BODY], image=dict(
            jpeg=base64.b64encode(buf.getvalue()).decode(), width=200, height=190))
        with tempfile.TemporaryDirectory() as folder, patch("group_photos.Client") as client, \
                patch("group_photos.translate_batch", return_value=["مقال مترجم"]):
            data = Path(folder)
            group_photos.refresh([row], data, self.end, include_body=True, paper_items={row["url"]: item})
            self.assertEqual(row["body"]["en"], [BODY])
            self.assertTrue((data / "group-media" / Path(row["image"]["src"]).name).is_file())
            client.return_value.retrieve.assert_not_called()
            with patch("group_photos.photo_sources", return_value={}):
                group_photos.refresh([row], data, self.end, include_body=True)
            self.assertNotIn("image", row)
            self.assertNotIn("body", row)

    def test_retry_english_echo_only_and_keep_financial_figures(self):
        text = "In the third quarter, profits rose 8.2%."
        ar = ["في الربع الثالث", "ارتفعت الأرباح 8.2%."]
        with patch("group_photos.translate_batch", side_effect=[[text], ar]) as translate:
            self.assertEqual(group_photos.translate_paragraphs([text], "en", "ar"), [" ".join(ar)])
            self.assertEqual(translate.call_args.args[0], ["In the third quarter,", "profits rose 8.2%."])
        with patch("group_photos.translate_batch", side_effect=[[text], ["ارتفعت الأرباح 18.2%."]]):
            self.assertEqual(group_photos.translate_paragraphs([text], "en", "ar"), [text])
