"""Exercise the actual collector entry point with a rotating feed and offline translation fixtures."""
import json
import tempfile
import unittest
from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from lxml import etree

import collect
import headlines
import reader
import translations
from translations import fingerprint


class PublishingTests(unittest.TestCase):
    def test_clean_source_to_frozen_edition_and_reader_retry(self):
        now = datetime.now(collect.ZONE)
        cutoff = now.replace(hour=6, minute=0, second=0, microsecond=0)
        if now < cutoff:
            cutoff -= timedelta(days=1)
        issued = (cutoff - timedelta(hours=2)).isoformat()
        cars = "‘Cars and Coffee’ testimony to vibrant US-Kuwait bonds"
        raw_cars = "&amp;amp;amp;amp;amp;#039;Cars and Coffee&amp;#039; testimony to vibrant US-Kuwait bonds"
        bahrain = "البحرين ومبادرة ما بعد الناتج المحلي الإجمالي نحو رؤية جديدة لقياس التنمية والرفاه الاقتصادي"
        full_title = "Bahrain and the Beyond GDP initiative explore how to measure development and economic well-being"
        arabic_copy = "يناقش التقرير الاقتصادي سبل قياس التنمية في البحرين وتطوير مؤشرات جديدة توضح أثر النمو الاقتصادي على مستويات المعيشة والرفاه في المجتمع البحريني."
        arabic_cars = "لقاء السيارات والقهوة يعكس حيوية العلاقات بين الولايات المتحدة والكويت"
        examples = [("cars", raw_cars, ""), ("bahrain", bahrain, arabic_copy), ("reprint", cars, "")]
        root = etree.Element("rss")
        channel = etree.SubElement(root, "channel")
        base = "https://fixture.example/"
        for slug, title, copy in examples:
            item = etree.SubElement(channel, "item")
            for field, value in (("link", base + slug), ("title", title), ("pubDate", issued)):
                etree.SubElement(item, field).text = value
            if copy:
                etree.SubElement(item, "{http://purl.org/rss/1.0/modules/content/}encoded").text = copy
        wire = etree.tostring(root, encoding="utf-8")
        calls = Counter()

        class FakeClient:
            def __init__(self, hosts, **kwargs):
                self.hosts = hosts

            def retrieve(self, url):
                calls[url] += 1
                if url == base + "rss":
                    return wire if calls[url] == 1 else b"<rss><channel/></rss>"
                if url == base + "bahrain":
                    return b"<html><body><main>Empty publisher template</main></body></html>"
                raise HTTPError(url, 403, "Forbidden", {}, None)

        source = dict(id="fixture", publisher="Fixture", publisher_url=base, routes=[base + "rss"],
                      source_type="press", route_type="rss", enabled=True, desk="market", allocation_market="BH",
                      permissions={k: "owner_reported" for k in ("collect_article", "store_body", "display_body")},
                      morning_reader={"route": base + "rss", "cache_days": 8, "content": {"body": True, "photo": False}})
        good = {bahrain: full_title, cars: arabic_cars, arabic_copy: "The report examines development and living standards in Bahrain."}
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            folder = Path(tmp)
            (folder / "rebuild").mkdir()
            (folder / "rebuild/sources.json").write_text(json.dumps({"sources": [source]}))
            data = folder / "web/data"
            data.mkdir(parents=True)
            for module, overrides in (
                (collect, dict(ROOT=folder, DATA=data, FILE=data/"news.json", READER_CACHE=data/"reader.json",
                               TRANSLATIONS=data/"translations.json", Client=FakeClient)),
                (reader, dict(DATA=data, MEDIA=data/"media", CACHE=data/"reader.json", Client=FakeClient)),
                (translations, dict(DATA=data, CACHE=data/"translations.json")),
                (headlines, dict(DATA=data, EDITS=data/"headline-edits.json", MODEL=folder/"unavailable")),
            ):
                stack.enter_context(patch.multiple(module, **overrides))
            stack.enter_context(patch.object(collect, "refresh_closes"))
            stack.enter_context(patch.object(translations, "translate_batch", side_effect=lambda texts, *_: [good[t] for t in texts]))
            bad = {fingerprint(bahrain): {"version": headlines.VERSION, "en": "Bahrain and the"}}
            headlines.EDITS.write_text(json.dumps(bad))
            self.assertTrue(collect.run(edition_date=cutoff.date().isoformat()))
            self.assertEqual(calls[base + "rss"], 1)
            snapshot = json.loads(collect.FILE.read_text())
            ed = snapshot["editions"][-1]
            self.assertEqual(len(ed["today"]), 2)
            self.assertEqual(len(ed["duplicateOf"]), 1)
            articles = [snapshot["items"][k] for k in ed["today"]]
            self.assertEqual({r["title"] for r in articles}, {cars, bahrain})
            bahrain_id = next(r["id"] for r in articles if r["title"] == bahrain)
            self.assertEqual(json.loads(reader.CACHE.read_text())[bahrain_id]["paragraphs"], [arabic_copy])
            self.assertEqual(ed["translatedHeadlines"][fingerprint(bahrain)], full_title)

            # An invalid edit or a subsequently damaged MT cache cannot replace yesterday's verified text.
            headlines.EDITS.write_text(json.dumps(bad))
            cache = json.loads(translations.CACHE.read_text())
            cache[fingerprint(bahrain)]["en"] = "Bahrain and the"
            translations.CACHE.write_text(json.dumps(cache))
            self.assertTrue(collect.run(reader_only=True))
            repaired = json.loads(collect.FILE.read_text())["editions"][-1]
            self.assertEqual(repaired["translatedHeadlines"], ed["translatedHeadlines"])
            self.assertEqual(repaired["duplicateOf"], ed["duplicateOf"])

            before = collect.FILE.read_bytes()
            ed["today"].append(ed["today"][0])
            with self.assertRaisesRegex(ValueError, "membership"):
                collect.save_state(snapshot, cache)
            self.assertEqual(collect.FILE.read_bytes(), before)

            # A source-bank refresh keeps the saved time window, skips unchanged
            # routes and includes the new country on a newly published card.
            title = "UK banks announce new investment in technology"
            good[title] = "بنوك المملكة المتحدة تعلن عن استثمارات جديدة في التكنولوجيا"
            extra = dict(source, id="british-news", allocation_market="GB",
                         routes=[base + "uk"], morning_reader=dict(source["morning_reader"],
                         route=base + "uk", content={"body": False, "photo": False}))
            register = folder / "rebuild/sources.json"
            register.write_text(json.dumps({"sources": [source, extra]}))
            wire = (f"<rss><channel><item><title>{title}</title><link>{base}uk-banks</link>"
                    f"<pubDate>{issued}</pubDate></item></channel></rss>").encode()
            def new_feed(_, url):
                calls[url] += 1
                self.assertEqual(url, base + "uk")
                return wire
            with patch.object(FakeClient, "retrieve", new_feed):
                self.assertTrue(collect.run(edition_date=ed["date"], refresh_sources=True))
                updated = json.loads(collect.FILE.read_text())
                latest = updated["editions"][-1]
                self.assertEqual(latest["cutoff"], ed["cutoff"])
                self.assertEqual(latest["availableAt"], ed["availableAt"])
                self.assertEqual(len(latest["today"]), 3)
                register.write_text(json.dumps({"sources": [extra]}))
                self.assertTrue(collect.run(edition_date=ed["date"], refresh_sources=True))
            self.assertEqual(calls[base + "rss"], 1)
            self.assertEqual(calls[base + "uk"], 1)
            refreshed = json.loads(collect.FILE.read_text())
            latest = refreshed["editions"][-1]
            self.assertEqual(set(latest["checks"]), {"british-news"})
            self.assertEqual(len(latest["today"]), 1)
            self.assertEqual(refreshed["items"][latest["today"][0]]["markets"], ["GB"])
