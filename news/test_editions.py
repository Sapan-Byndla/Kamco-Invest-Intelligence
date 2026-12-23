import unittest
import json
import subprocess
import tempfile
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from duplicates import consolidate
from translations import fingerprint


class EditionTests(unittest.TestCase):
    def test_local_edit_timeout_splits_pending_titles_and_keeps_later_batches(self):
        import headlines
        titles = [f"UK banks report profits of {i} million" for i in range(1, 8)]
        items = {title: {"title": title} for title in titles}
        edition = dict(lead=[], today=titles, archive=titles)
        cache = {fingerprint(t): {"source": "en", "ar": ""} for t in titles}
        calls = []

        def request(endpoint, payload):
            batch = json.loads(payload["messages"][1]["content"])
            calls.append(len(batch))
            if len(batch) > 1:
                raise subprocess.CalledProcessError(28, "curl")
            text = f"بنوك المملكة المتحدة تسجل أرباحا بقيمة {batch[0].split()[-2]} مليون"
            message = {"content": json.dumps({"titles": [text]})}
            return {"choices": [{"finish_reason": "stop", "message": message}]}

        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            with patch.multiple(headlines, DATA=dest, EDITS=dest/"edits.json", MODEL=Path(__file__),
                                server_binary=lambda: __file__, model_session=lambda *a, **kw: nullcontext(request)):
                with self.assertLogs(level="WARNING"):
                    headlines.refine(dict(items=items, editions=[edition]), cache)
                saved = json.loads(headlines.EDITS.read_text())
                self.assertEqual(calls, [6] + [1] * 7)
                self.assertTrue(all(saved[fingerprint(t)]["ar"] for t in titles))

    def test_cached_incomplete_headlines_are_removed_even_without_model_time(self):
        import headlines

        title = "البحرين ومبادرة ما بعد الناتج المحلي الإجمالي نحو رؤية جديدة لقياس التنمية والرفاه الاقتصادي"
        key = fingerprint(title)
        baseline = "Bahrain and the Beyond GDP initiative explore how to measure development and economic well-being"
        state = {"items": {"story": {"title": title}}, "editions": [{"today": ["story"], "lead": [], "archive": ["story"]}]}
        with tempfile.TemporaryDirectory() as folder, patch.object(headlines, "DATA", Path(folder)), patch.object(headlines, "EDITS", Path(folder) / "edits.json"):
            headlines.EDITS.write_text(json.dumps({key: {"version": "legacy", "en": "Bahrain and the"}}))
            headlines.refine(state, {key: {"source": "ar", "en": baseline}}, deadline=1)
            self.assertNotIn(key, json.loads(headlines.EDITS.read_text()))
            headlines.refine(state, {key: {"source": "ar", "en": "Bahrain and the"}}, deadline=1)
            self.assertIsNone(json.loads(headlines.EDITS.read_text())[key]["en"])

    def test_bilingual_edits_keep_figures_and_do_not_end_mid_phrase(self):
        from headlines import valid_edit

        source = "Egypt unlocks another $2.3 billion IMF loan after restoring economic stability"
        complete = "مصر تحصل على قرض جديد بقيمة ٢٫٣ مليار دولار من صندوق النقد الدولي بعد استعادة الاستقرار الاقتصادي"
        self.assertTrue(valid_edit(source, complete, "ar", complete))
        self.assertFalse(valid_edit(source, complete.split(" بعد")[0] + " بعد", "ar", complete))
        self.assertFalse(valid_edit(source, complete.replace("٢٫٣", "٣٫٢"), "ar", complete))
        self.assertFalse(valid_edit(source, source, "ar", complete))

    def test_equivalent_amounts_and_quarters_survive_translation(self):
        from headlines import figures

        self.assertEqual(figures("١٨ ألف درهم في الربع الثالث"), figures("18,000 dirhams in Q3"))
        self.assertEqual(figures("SAR10.4 M contract"), figures("عقد بقيمة 10.4 مليون ريال"))
        self.assertNotEqual(figures("700 thousand barrels"), figures("700 million barrels"))

    def test_delayed_reprints_keep_the_canonical_link_on_a_second_pass(self):
        title = "Oman and Bahrain discuss bilateral investment and trade cooperation between their business delegations"
        items = {key: dict(id=key, source=key, title=title, markets=["OM", "BH"], evidence=5,
                           score=70, materiality=25, issued=issued) for key, issued in
                 (("a", "2026-12-10T22:00:00+03:00"), ("b", "2026-12-12T19:00:00+04:00"))}
        edition = dict(today=["b"], archive=["a","b"], checks={}, duplicateOf={"earlier-copy":"a"})
        tx = {fingerprint(title): {"source":"en"}}
        for _ in range(2):
            consolidate(edition, items, tx, {})
            self.assertEqual(edition["archive"], ["b"])
            self.assertEqual(edition["duplicateOf"], {"earlier-copy":"b", "a":"b"})

    def test_top_five_includes_stories_under_eighty_after_consolidation(self):
        from placement import top_five

        rows = [
            dict(id=str(i), score=60 + i, materiality=15, issued="2026-12-12T10:00:00Z")
            for i in range(7)
        ]
        self.assertEqual(top_five(rows), ["6", "5", "4", "3", "2"])
        self.assertEqual(top_five(rows[:2]), ["1", "0"])

    def test_wire_translation_groups_one_event_and_keeps_changed_amount(self):
        titles = [
            "UAE Aid Agency finances AED 40 million solar power project in the Comoros",
            "وكالة الإمارات للمساعدات الدولية تموّل مشروعاً للطاقة الشمسية بقيمة 40 مليون درهم في جزر القمر",
            "UAE Aid Agency finances AED 60 million solar power project in the Comoros",
        ]
        items = {}
        translations = {}
        for i, title in enumerate(titles):
            key = str(i)
            items[key] = dict(
                id=key,
                title=title,
                source=key,
                evidence=10 - i,
                score=65,
                materiality=30,
                markets=["AE"],
                issued="2026-12-09T15:00:00Z",
            )
            translations[fingerprint(title)] = {
                "en": (
                    "The UAE Agency for International Aid funds a solar energy project worth 40 million dirhams in the Comoros"
                    if i == 1
                    else title
                )
            }
        edition = dict(
            archive=list(items),
            today=list(items),
            lead=list(items),
            checks={k: dict(duplicate=0, published=1) for k in items},
        )
        self.assertEqual(consolidate(edition, items, translations, {}), {"1": "0"})
        for k in ("archive", "today", "lead"):
            self.assertEqual(edition[k], ["0", "2"])

    def test_responses_by_different_countries_remain_distinct(self):
        items, translations = {}, {}
        for country in ("Qatar", "UAE"):
            title = f"{country} strongly condemns the Houthi strike targeting a gas station in Saudi Arabia"
            items[country] = dict(
                id=country,
                title=title,
                source=country,
                markets=["SA", country],
                score=86,
                evidence=5,
                materiality=30,
                issued="2026-12-09T15:00:00Z",
            )
            translations[fingerprint(title)] = {}
        e = dict(today=list(items), archive=list(items), checks={})
        self.assertEqual(consolidate(e, items, translations, {}), {})
