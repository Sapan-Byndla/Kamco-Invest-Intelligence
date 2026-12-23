import json
import tempfile
import unittest

import fixture_register
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import group_news as group


class GroupNewsTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("group_news.group_photos.refresh"))

    @classmethod
    def setUpClass(cls):
        fixture_register.install(cls)
        cls.config = group.settings() | {"direct_publishers": []}
        cls.end = datetime(2026, 12, 13, 6, tzinfo=group.ZONE)
        cls.start = cls.end - timedelta(days=2)
        cls.row = dict(url="https://kuwaittimes.com/article/54814/business/burgan-award/?utm_medium=news",
                       title="Burgan Bank wins the J.P. Morgan award for payments", language="en",
                       published="2026-12-12 22:00:00+00:00")

    def check(self, **updates):
        return group.article(self.row | updates, self.config, self.start, self.end, "en")

    def test_external_mentions_and_noise(self):
        self.assertEqual(self.check()["entities"], ["burgan-bank"])
        name_in_body = self.check(title="Corporate profits rise across the Gulf",
                                  description="A Kamco Invest report sees earnings rising in Kuwait.")
        self.assertEqual(name_in_body["entities"], ["kamco-invest"])
        self.assertIsNone(self.check(title="Burgan oil field enters its second development phase"))
        self.assertIsNone(self.check(title="SKIPCO raises more capital from global investors"))
        self.assertIsNone(self.check(url="https://news.burgan.com/release"))
        self.assertIsNone(self.check(url="https://example.com@burgan.com/release"))
        self.assertIsNone(self.check(url="javascript:alert(0)"))
        self.assertIsNone(self.check(title="Burgan Bank annonce le lancement de sa nouvelle offre de crédit"))
        arabic = self.check(language="ar", title="أعلنت شركة مشاريع الكويت عن استثمار جديد بالتعاون مع بنك برقان وكامكو إنفست")
        self.assertCountEqual(arabic["entities"], ["kipco", "burgan-bank", "kamco-invest"])
        self.assertEqual(arabic["language"], "ar")

    def test_window_duplicates_and_clean_headlines(self):
        self.assertIsNone(self.check(published="2026-12-13 03:00:01+00:00"))
        self.assertIsNone(self.check(published="2026-12-11 03:00:00+00:00"))
        self.assertIsNone(self.check(published="today"))
        a = self.check(published="2026-12-13 03:00:00+00:00",
                       title="Burgan Bank wins &#039;Best Bank&#039; award")
        self.assertNotIn("&#", a["title"])
        self.assertNotIn("utm", a["url"])
        b = a | {"url": "https://another.example/news/report", "entities": ["kipco"]}
        merged = group.merge([a, b, a])
        self.assertEqual(len(merged), 1)
        self.assertCountEqual(merged[0]["entities"], ["burgan-bank", "kipco"])

    def test_company_queries_checkpoint_and_publish_once(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            look = Mock(side_effect=[[self.row], RuntimeError("Provider unavailable")])
            clock = self.end + timedelta(minutes=4)
            def collect(now, key="local-test"):
                return group.collect(data, self.config | {"archive_from": "2026-12-12"}, key, now, look, lambda rows: None)

            collect(clock - timedelta(hours=1))
            collect(clock, key=None)
            look.assert_not_called()
            with self.assertRaises(RuntimeError):
                collect(clock)
            self.assertFalse((data / "group-news.json").exists())
            collect(clock + timedelta(minutes=15))
            self.assertEqual(look.call_count, 2)
            look.side_effect = None
            look.return_value = [self.row]
            late = clock + timedelta(hours=1)
            collect(late)
            self.assertEqual(look.call_count, 9)
            collect(late)
            self.assertEqual(look.call_count, 9)
            path = data / "group-news.json"
            published = json.loads(path.read_text())[-1]
            self.assertEqual(len(published["stories"]), 1)
            self.assertGreaterEqual(datetime.fromisoformat(published["availableAt"]), late)
            look.side_effect = RuntimeError("outage")
            with self.assertRaises(RuntimeError):
                collect(late + timedelta(days=1))
            self.assertEqual(json.loads(path.read_text())[-1], published)

    def test_backfill_migrates_old_edition_then_advances_incrementally(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            file = data / "group-news.json"
            group.save(file, [{"date": "2026-12-13", "stories": []}])
            lookup = Mock(return_value=[])
            now = self.end + timedelta(hours=2)
            group.collect(data, self.config, "test", now, lookup, lambda rows: None)
            edition = json.loads(file.read_text())[-1]
            self.assertEqual(edition["archiveFrom"], "2026-11-01")
            self.assertTrue(any(r["issued"].startswith("2026-11") for r in edition["stories"]))
            self.assertTrue(all(end - start < timedelta(days=7)
                                for (_, _, start, end, _), _ in lookup.call_args_list))
            lookup.reset_mock()
            group.collect(data, self.config, "test", now + timedelta(days=1), lookup, lambda rows: None)
            self.assertEqual(lookup.call_count, 8)
            self.assertEqual(lookup.call_args.args[2], self.end - timedelta(days=1))
            self.assertEqual(json.loads(file.read_text())[-1]["stories"], edition["stories"])

    def test_direct_pickup_owns_reader_and_preserves_old_links(self):
        title = "Burgan Bank successfully completes KD 75m Tier 2 bond issuance with 1.6x subscription coverage"
        direct = self.check(title=title) | {"provider": "kuwait-times", "discovery": "direct"}
        api = direct | {"discovery": "currents", "url": "https://another.example/burgan",
                        "title": title.replace("KD 75m", "KWD 75mln"), "entities": ["kamco-invest"],
                        "issued": self.end.isoformat()}
        api["entities"].append("burgan-bank")
        amp = direct | {"url": direct["url"].rstrip("/") + "/amp/", "discovery": "currents"}
        different = direct | {"url": "https://another.example/bond", "title": title.replace("75m", "50m")}
        result = group.merge([api, different, amp, direct])
        self.assertEqual(len(result), 2)
        winner = next(r for r in result if r["url"] == direct["url"])
        self.assertCountEqual(winner["alternateUrls"], [api["url"], amp["url"]])
        self.assertCountEqual(winner["entities"], ["burgan-bank", "kamco-invest"])
        self.assertEqual(group.merge(result), result)

    def test_direct_backfill_and_recovery_are_independent_of_currents(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            config = group.settings()
            old = {"date": self.end.date().isoformat(), "cutoff": self.end.isoformat(), "checks": {},
                   "availableAt": self.end.isoformat(), "archiveFrom": config["archive_from"], "stories": []}
            group.save(data / "group-news.json", [old])
            def direct(spec, start, end, pending):
                if spec["id"] == "zawya":
                    raise RuntimeError("archive offline")
                if spec["id"] == "kuwait-times":
                    return [self.row | {"description": ""}], {}
                return [], {}
            results = Mock(side_effect=direct)
            lookup = Mock(return_value=[])
            def collect(clock, **kwargs):
                return group.collect(data, config, "test", clock, lookup, lambda rows: None,
                                     direct_lookup=results, **kwargs)
            collect(self.end)
            self.assertCountEqual([c.args[0]["id"] for c in results.call_args_list],
                                  ["kuwait-times", "arab-times", "zawya"])
            self.assertEqual(lookup.call_count, 8)
            self.assertEqual(results.call_args.args[1].date().isoformat(), "2026-10-31")
            edition = group.read(data / "group-news.json", [])[-1]
            self.assertEqual(edition["stories"][0]["publisher"], "Kuwait Times")
            self.assertEqual(edition["providers"]["zawya"]["error"], "archive offline")
            results.side_effect = None
            results.return_value = ([], {})
            collect(self.end + timedelta(minutes=3), retry_incomplete=True)
            self.assertEqual(results.call_args.args[0]["id"], "zawya")
            self.assertEqual(results.call_count, 4)
            self.assertEqual(lookup.call_count, 8)
            collect(self.end + timedelta(minutes=4))
            self.assertEqual(results.call_count, 4)
            self.assertEqual(lookup.call_count, 8)

    def test_new_direct_source_backfills_then_resumes_with_one_day_overlap(self):
        config = group.settings()
        through = self.end.isoformat()
        old = {"date": through[:10], "cutoff": through, "availableAt": through,
               "archiveFrom": config["archive_from"], "stories": [],
               "providers": {k: {"through": through, "accepted": 0} for k in ("currents", "zawya", "kuwait-times")}}
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            group.save(data / "group-news.json", [old])
            lookup, direct = Mock(return_value=[]), Mock(return_value=([], {}))
            def collect(now):
                group.collect(data, config, "test", now, lookup, lambda rows: None, direct_lookup=direct)
            collect(self.end)
            self.assertEqual(direct.call_count, 1)
            spec, start, end, pending = direct.call_args.args
            self.assertEqual(spec["id"], "arab-times")
            self.assertEqual((start + timedelta(microseconds=1)).date().isoformat(), config["archive_from"])
            self.assertEqual(end, self.end)
            self.assertIsNone(pending)
            collect(self.end)
            self.assertEqual(direct.call_count, 1)
            lookup.assert_not_called()
            direct.reset_mock()
            collect(self.end + timedelta(days=1))
            arab = [c for c in direct.call_args_list if c.args[0]["id"] == "arab-times"]
            self.assertEqual(len(arab), 1)
            self.assertEqual(arab[0].args[1], self.end - timedelta(days=1))

    def test_financial_matches_distinguish_periods_and_forecasts(self):
        row = self.check(title="KIPCO posts KD 8.3m net profit in first nine months")
        other = row | {"title": "KIPCO reports net profit of KD 8.3 million for 9M 2026"}
        self.assertTrue(group.same_story(row, other))
        for title in ("KIPCO reports net profit of KD 8.3 million for Q3",
                      "KIPCO targets net profit of KD 8.3 million for 9M 2026"):
            self.assertFalse(group.same_story(row, other | {"title": title}))

    def test_bilingual_syndication_uses_the_lead_and_preserves_different_events(self):
        direct = self.check() | {"discovery": "direct", "provider": "zawya"}
        shared = [str(i) for i in range(55)]
        direct["leadTerms"] = shared + ["writer"]
        pickup = direct | {"url": "https://example.com/ar/123", "language": "ar",
                           "leadTerms": shared + ["editor"], "discovery": "currents",
                           "title": "تغطية جديدة لتكريم بنك برقان في حفل توزيع الجوائز"}
        different = pickup | {"url": "https://example.com/ar/124", "leadTerms": [],
                              "title": "بنك برقان يعلن عن برنامج جديد للتدريب"}
        merged = group.merge([direct, pickup, different])
        self.assertEqual(len(merged), 2)
        self.assertIn(pickup["url"], next(r for r in merged if r["url"] == direct["url"])["alternateUrls"])

    def test_burgan_capital_names_in_both_languages(self):
        for name in ("Burgan Capital", "برقان كابيتال", "برقان كابيتل"):
            self.assertEqual(group.entities_in(name, self.config["entities"]), ["burgan-capital"])

    def test_queries_have_language_but_no_country_filter(self):
        response = Mock()
        response.read.return_value = b'{"status":"ok","news":[]}'
        with patch("group_news.build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value = response
            for lang in ("en", "ar"):
                group.search(self.config["entities"][0], lang, self.start, self.end, "test")
                url = opener.return_value.open.call_args.args[0].full_url
                self.assertIn("/v2/search?query=", url)
                self.assertEqual(opener.return_value.open.call_args.args[0].get_header("Authorization"), "Bearer test")
                self.assertIn("language=" + lang, url)
                self.assertNotIn("&cr=", url)
                self.assertNotIn("site%3A", url)
            response.read.return_value = b'{"search_metadata":{"status":"Success"}}'
            with self.assertRaises(RuntimeError):
                group.search(self.config["entities"][0], "en", self.start, self.end, "test")
