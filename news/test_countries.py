"""Country attribution for the bilingual Market News and Sector Watch feeds."""
from datetime import datetime
import unittest
from unittest.mock import Mock

from lxml import etree

from collect import changed_routes
from duplicates import signature
from listings import COUNTRIES, ZONES, canonical, classify, country_relevance, generic, origin_hosts
from placement import event_key
from sources import DOMAINS, official_feed


class PublisherRefreshTests(unittest.TestCase):
    main = "https://publisher.example/business"
    markets = "https://publisher.example/markets"
    economy = "https://publisher.example/economy"

    def setUp(self):
        self.routes = [self.main, self.markets, self.economy]
        self.source = {"morning_reader": {"route": self.main}, "routes": self.routes.copy()}

    def test_new_source_has_no_saved_check(self):
        self.assertTrue(changed_routes(self.source, None))
        self.assertTrue(changed_routes(self.source, {}))

    def test_identical_primary_and_secondary_routes_are_skipped(self):
        self.assertFalse(changed_routes(self.source, {"route": self.main, "routes": self.routes}))

    def test_changed_primary_is_fetched_even_if_routes_are_unchanged(self):
        self.assertTrue(changed_routes(self.source, {"route": self.economy, "routes": self.routes}))

    def test_changed_secondary_routes_or_publisher_order_trigger_refresh(self):
        for old_routes in ([self.main, self.markets], [self.main, self.economy, self.markets],
                           [self.main, self.markets, "https://publisher.example/technology"]):
            with self.subTest(previous=old_routes):
                self.assertTrue(changed_routes(self.source, {"route": self.main, "routes": old_routes}))

    def test_legacy_primary_only_check_covers_just_one_route(self):
        previous = {"route": self.main}
        source = dict(self.source, routes=[self.main])
        self.assertFalse(changed_routes(source, previous))
        self.assertTrue(changed_routes(source, {"route": self.markets}))
        self.assertTrue(changed_routes(self.source, previous))


class CountryTests(unittest.TestCase):
    global_press = {"source_type": "press", "allocation_market": "GLOBAL"}

    def test_registered_bbc_article_host_and_tracking_parameters(self):
        feed = "https://feeds.bbci.co.uk/news/business/rss.xml"
        source = dict(publisher_url="https://www.bbc.com/news", routes=[feed],
                      morning_reader={"article_hosts": ["www.bbc.co.uk"]})
        hosts = origin_hosts(source)
        article = "https://www.bbc.co.uk/news/articles/example"
        self.assertEqual(canonical(feed, article + "?at_medium=RSS&at_campaign=rss", hosts), article)
        self.assertEqual(canonical(feed, article.replace("co.uk", "co.uk.example.org"), hosts), "")
        self.assertEqual(canonical(feed, article + "?edition=2", hosts), article + "?edition=2")
        self.assertEqual(canonical(feed, "https://www.ft.com/content/123?syn-25a6b1a6=1",
                                   {"www.ft.com"}), "https://www.ft.com/content/123")

    def test_new_issuer_and_investment_headlines(self):
        for title, market, sector in [
            ("Burgan Bank raises financing", "KW", "banks"),
            ("BYD reports electric vehicle sales in China", "CN", "consumer"),
            ("US investment advisers report higher fees", "US", "financial-services"),
            ("UK house prices rise", "GB", "real-estate"),
            ("OpenAI opens London office", "GB", "technology"),
        ]:
            self.assertEqual(classify(title, "", self.global_press)[:2], ([market], sector))

    def test_country_roster_and_cross_border_headlines(self):
        self.assertEqual(list(COUNTRIES), ["KW", "SA", "AE", "QA", "BH", "OM",
                                           "EG", "JO", "MA", "US", "GB", "CN"])
        self.assertEqual(set(COUNTRIES), set(ZONES))
        self.assertNotIn("ins-tn", DOMAINS)
        for title, codes in [
            ("U.S. and U.K. banks invest in Chinese technology", ["US", "GB", "CN"]),
            ("UK inflation steady ahead of Bank of England decision", ["GB"]),
            ("Shanghai stocks climb as Beijing expands stimulus", ["CN"]),
            ("Wall Street rises as the S&P 500 sets a record", ["US"]),
            ("Fed raises rates by 25 basis points", ["US"]),
            ("Kuwait expands trade with China and the United States", ["KW", "US", "CN"]),
            ("ارتفاع أرباح المصارف البريطانية في الصين", ["GB", "CN"]),
            ("بورصة لندن تتراجع مع صعود الأسهم الأمريكية والصينية", ["US", "GB", "CN"]),
            ("جهاز الاستثمار العُماني يستثمر في صندوق بريطاني", ["OM", "GB"]),
            ("Tunisia reports higher investment", ["GL"]),
        ]:
            with self.subTest(title=title):
                self.assertEqual(classify(title, "", self.global_press)[0], codes)

    def test_currency_pronouns_and_tags_do_not_prove_market(self):
        for title in [
            "Oil exports resume across Latin America",
            "Bond issuer announces a US$500 million sukuk",
            "A strong U.S. dollar weighs on oil prices",
            "Consumer data tells us little about inflation",
            "إصدار السندات بمليار دولار أمريكي",
        ]:
            with self.subTest(title=title):
                self.assertEqual(classify(title, "", self.global_press)[0], ["GL"])
        self.assertEqual(classify("Nasdaq Dubai lists new sukuk", "USA", self.global_press)[0], ["AE"])
        self.assertEqual(classify("Gold prices ease", "China UK US", self.global_press)[0], ["GL"])
        self.assertEqual(classify("Oil output rises", "UK news", self.global_press)[0], ["GB"])

    def test_domestic_feed_fallback_and_territorial_priority(self):
        british = dict(self.global_press, allocation_market="GB")
        scoped = dict(british, domestic_scope=True)
        self.assertEqual(classify("Oil production rises", "", british)[0], ["GL"])
        self.assertEqual(classify("Oil production rises", "", scoped)[0], ["GB"])
        self.assertEqual(classify("Saudi oil exports to China rise", "", scoped)[0], ["SA", "CN"])
        self.assertEqual(country_relevance(["SA", "CN"]), 30)
        self.assertEqual(country_relevance(["GB", "US"]), 25)
        self.assertEqual(country_relevance(["GL"]), 20)

    def test_publisher_timezones_and_relevance(self):
        url = "https://example.com/rss"
        for code, offset in (("GB", "+01:00"), ("US", "-04:00"), ("CN", "+08:00")):
            client = Mock(hosts={"example.com"})
            client.retrieve.return_value = b"""<rss><channel><item>
               <link>https://example.com/item</link><title>Bank lending rebounds</title>
               <pubDate>2026-06-04T08:30:00</pubDate></item></channel></rss>"""
            source = dict(id="bank", publisher="Bank", allocation_market=code, source_type="central_bank",
                          route_type="rss", routes=[url], morning_reader={"route": url})
            row, = generic(source, client, {"candidates": 0})
            self.assertEqual(row["markets"], [code])
            self.assertEqual(row["relevance"], 25)
            self.assertEqual(row["issued"], "2026-06-04T08:30:00" + offset)

    def test_fed_and_local_banks_are_distinct_decisions(self):
        client = Mock()
        client.retrieve.return_value = b'<main>Monetary policy release</main>'
        feed = etree.fromstring(b"""<rss><channel><item>
            <title>Federal Reserve issues FOMC statement</title>
            <link>https://www.federalreserve.gov/newsevents/pressreleases/example.htm</link>
            <pubDate>Thu, 10 Dec 2026 08:00:01 +0300</pubDate></item></channel></rss>""")
        row, = official_feed({"id": "federal-reserve", "publisher": "Federal Reserve"},
                             client, feed, datetime.fromisoformat("2026-12-09T06:00:00+03:00"))
        self.assertEqual(row["markets"], ["US"])
        keys = {event_key(dict(row, title=title)) for title in (
            "Fed cuts interest rates", "BoE cuts rates after Fed action",
            "PBOC cuts rates after Fed action")}
        self.assertEqual(len(keys), 3)
        self.assertEqual(signature("U.S. and U.K. banks"), signature("USA and British banks"))
