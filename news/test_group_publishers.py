import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from group_publishers import discover, direct_page

NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


class PublisherArchiveTests(unittest.TestCase):
    def test_boundary_months_and_bilingual_sitemaps(self):
        end = datetime(2026, 12, 1, 3, tzinfo=timezone.utc)
        start = end - timedelta(hours=48)
        base = "https://www.zawya.com"
        maps = [f"{base}/sitemaps/{lang}/article-2026-{month}.xml"
                for lang in ("en", "ar") for month in (10, 11, 12)]
        index = f'<sitemapindex xmlns="{NS}">' + "".join(f"<sitemap><loc>{m}</loc></sitemap>" for m in maps) + "</sitemapindex>"
        urls = f'<urlset xmlns="{NS}"><url><loc>{base}/ar/بنك-برقان-23</loc></url><url><loc>https://other.example/en/burgan</loc></url></urlset>'
        spec = dict(id="zawya", hints=["برقان"], sitemap=base + "/sitemap.xml")
        client = Mock(hosts={"www.zawya.com"})
        client.retrieve.side_effect = [s.encode() for s in [index, urls, urls, urls, urls]]
        result = discover(client, spec, start, end)
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0].startswith(base + "/ar/%"))
        self.assertFalse(any("-10.xml" in c.args[0] for c in client.retrieve.call_args_list))

    def test_read_publication_date_and_article_mentions_only(self):
        client = Mock(hosts={"kuwaittimes.com"})
        client.retrieve.return_value = b'''<html lang="en"><head><meta name="datePublished" content="2026-12-14T22:01:00+03:00">
            <meta name="dateModified" content="2026-12-15T12:00:00+03:00"></head><body>
            <nav>KIPCO</nav><h1>Health awareness campaign concludes</h1><div class="article-body"><p>
            Burgan Bank ran the campaign for the benefit of employees and members of the community across Kuwait,
            with sessions on preventive health and early screening.</p></div></body></html>'''
        row = direct_page(client, "kuwait-times", "https://kuwaittimes.com/article/1/report/")
        self.assertEqual(row["published"], "2026-12-14T22:01:00+03:00")
        self.assertIn("Burgan Bank", row["description"])
        self.assertNotIn("KIPCO", row["description"])
