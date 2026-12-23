"""The daily worker must never substitute a different issue or a model pick."""
import hashlib
import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import research_reports as reports

NOW = datetime(2026, 12, 21, 6, 5, tzinfo=reports.ZONE)


def example():
    return {lang: [dict(page=1, pages=[1, 2], text=f"{lang} finding {n}") for n in range(8)]
            for lang in ("en", "ar")}


class DailyBriefTests(unittest.TestCase):
    def setUp(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(reports, "DATA", data))
        self.db = self.enterContext(closing(reports.connect()))
        self.client = Mock(offline=True)
        self.model = self.enterContext(patch.object(reports, "model_session"))
        self.generic = self.enterContext(patch.object(reports, "summarize"))

    def queue(self, key, series, language="en"):
        raw = f"PDF #{key}".encode()
        sha = hashlib.sha256(raw).hexdigest()
        reports.save_pdf(raw, sha)
        with self.db:
            self.db.execute("""INSERT INTO reports(id,source,day,title,language,available,sha,pages,wanted)
                VALUES(?,?,?,?,?,?,?,2,1)""",
                (key, "inbox:" + sha, "2026-12-21", "Publisher title", language, NOW.isoformat(), sha))
            self.db.execute("INSERT INTO series_issues VALUES(?,?,?,0)", (series, key, NOW.isoformat()))
        return sha

    def test_english_source_is_parsed_once_even_when_arabic_is_first(self):
        arabic = self.queue("1", 456, "ar")
        reports.work(self.db, self.client, NOW)
        self.assertEqual(self.db.execute("SELECT count(*) FROM briefs").fetchone()[0], 0)
        english = self.queue("2", 456)
        with self.db:
            self.db.execute("INSERT INTO briefs VALUES(?,2,'en','[]')", (english,))
        with patch("mena_daily.build_pair", return_value=example()) as parse:
            reports.work(self.db, self.client, NOW)
            with self.db:
                self.db.execute("UPDATE reports SET wanted=2")
            reports.work(self.db, self.client, NOW)
            parse.assert_called_once_with(b"PDF #2", "2026-12-21")
        saved = self.db.execute("SELECT * FROM briefs WHERE version=3").fetchall()
        self.assertEqual({r["sha"] for r in saved}, {english})
        self.assertNotEqual(english, arabic)
        self.assertEqual({r["language"]: json.loads(r["findings"]) for r in saved}, example())
        self.generic.assert_not_called()
        self.model.assert_not_called()
        self.client.retrieve.assert_not_called()

    def test_incomplete_pair_is_held_for_review_and_retries(self):
        self.queue("3", 457)
        for kind in ("short", "bad page", "mismatched", "bad lead"):
            with self.subTest(kind=kind):
                pair = example()
                if kind == "short":
                    pair["ar"].pop()
                elif kind == "bad page":
                    pair["ar"][0]["pages"] = [1, 3]
                elif kind == "mismatched":
                    pair["ar"][0]["pages"] = [1]
                else:
                    pair["en"][0]["lead"] = "Unrelated"
                with self.db:
                    self.db.execute("UPDATE reports SET retry=0")
                with patch("kuwait_daily.build_pair", return_value=pair), self.assertLogs(level="WARNING"):
                    reports.work(self.db, self.client, NOW)
                row = self.db.execute("SELECT * FROM reports").fetchone()
                self.assertTrue(row["wanted"] and row["retry"] and row["error"].startswith("Daily summary:"))
                self.assertEqual(self.db.execute("SELECT count(*) FROM briefs").fetchone()[0], 0)
        self.model.assert_not_called()
        self.generic.assert_not_called()

    def test_local_rebuild_leaves_other_reports_and_old_briefs_alone(self):
        self.queue("4", 457)
        other = self.queue("5", 472)
        with self.db:
            self.db.execute("INSERT INTO briefs VALUES(?,2,'en','[]')", (other,))
        with patch("kuwait_daily.build_pair", return_value=example()), patch("builtins.print"), \
                patch.object(reports, "Client") as network:
            reports.run(daily_briefs_only=True)
        network.assert_not_called()
        self.assertEqual(self.db.execute("SELECT count(*) FROM briefs WHERE version=3").fetchone()[0], 2)
        self.assertEqual(self.db.execute("SELECT findings FROM briefs WHERE sha=?", (other,)).fetchone()[0], "[]")
        self.assertEqual(self.db.execute("SELECT wanted FROM reports WHERE id='5'").fetchone()[0], 1)

    def test_publisher_reusing_yesterdays_file_does_not_attach_stale_findings(self):
        self.queue("10", 456)
        self.queue("11", 456)
        pdf = b"%PDF-previous"
        with self.db:
            self.db.execute("UPDATE reports SET sha=?,day='2026-12-20' WHERE id='10'",
                            (hashlib.sha256(pdf).hexdigest(),))
            self.db.execute("UPDATE reports SET sha=NULL WHERE id='11'")
        row = self.db.execute("SELECT * FROM reports WHERE id='11'").fetchone()
        self.client.retrieve.return_value = pdf
        with patch.object(reports, "pdf_link", return_value="previous.pdf"), \
                patch.object(reports, "PdfReader", return_value=Mock(pages=[1,2])), \
                self.assertRaisesRegex(ValueError, "different issue date"):
            reports.fetch_document(self.db, self.client, row, NOW)
        self.assertIsNone(self.db.execute("SELECT sha FROM reports WHERE id='11'").fetchone()[0])

    def test_catalogue_repoll_does_not_requeue_a_complete_pair(self):
        self.queue("7", 456)
        self.queue("8", 456, "ar")
        with patch("mena_daily.build_pair", return_value=example()):
            reports.work(self.db, self.client, NOW)
        self.client.retrieve.return_value = b"".join(
            f'<div class="views-row"><time datetime="2026-12-21"></time><div class="views-field-title"><a href="/node/{key}">MENA Markets Daily Report - {lang}</a></div></div>'.encode()
            for key,lang in [(7,"En"), (8,"Ar")])
        reports.collect_series(self.db, self.client, 456, NOW)
        self.assertEqual(self.db.execute("SELECT sum(wanted) FROM reports").fetchone()[0], 0)
        with self.db:
            self.db.execute("DELETE FROM briefs WHERE language='ar'")
        reports.collect_series(self.db, self.client, 456, NOW)
        self.assertEqual([r[0] for r in self.db.execute("SELECT id FROM reports WHERE wanted=1")], ["7"])
