"""Tests for the deterministic Kuwait brief, with optional local PDF replays."""
from decimal import Decimal as D
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import kuwait_daily as daily


class KuwaitDailyTests(TestCase):
    def test_signed_and_parenthesised_zero_is_flat(self):
        for value in ("0.0%", "(0.0%)", "-0.0%"):
            self.assertEqual(daily._move(daily._number(value)), "was flat")
            self.assertEqual(daily._ar_index("السوق العام", daily._number(value)), "استقر مؤشر السوق العام")
        self.assertEqual(daily._move(daily._number("(1.2%)")), "fell 1.2%")
        self.assertEqual(daily._move(daily._number("1.2%")), "rose 1.2%")

    def test_all_share_precise_close_and_correct_return_columns(self):
        cover = ("All Share Market Index 8,602.2 ▲ 0.0% (0.2%) (3.4%)\n"
                 "3,096.0 29.9 10.4% All Share Market Index 8,602.22 1.8 0.0% (0.2%) (3.4%)")
        self.assertEqual(daily._benchmark(cover, "All Share Market Index"),
                         (D("8602.22"), D("0.0"), D("-3.4")))
        with self.assertRaises(ValueError):
            daily._benchmark(cover.splitlines()[0], "All Share Market Index")

    def test_sector_rankings_follow_data_and_isolate_single_stock_outlier(self):
        stock = daily.Stock("Issuer A", D(1), 10, 1000, 3)
        other = daily.Stock("Issuer B", D(2), 20, 2000, 3)
        sectors = [daily.Sector(s, D(change), D(change), D(3), value, (stock, other), 3)
                   for s, change, value in (("Energy", 4, 500), ("Insurance", -7, 50000),
                                            ("Banks", 2, 15000), ("Technology", -1, 100000))]
        sectors.append(daily.Sector("Utilities", D(8), D(25), D(1), 1000, (stock,), 7))
        dtd, ytd = daily._sectors(sectors, False, str)
        self.assertIn("Utilities (+8.0%) and Energy (+4.0%)", dtd["text"])
        self.assertIn("KWD 500", dtd["text"])
        self.assertIn("Energy (+4.0%) and Banks (+2.0%)", ytd["text"])
        self.assertIn("one stock, Issuer A", ytd["text"])
        self.assertEqual(ytd["pages"], [1, 3, 7])

    def test_valuation_requires_precise_matching_premier_close(self):
        text = ("P/E (X) P/BV (X) Yield Beta ROE Subtotal- Premier Market Stocks 9,052.01 (4.61) "
                "(0.1%) 43,019 100% 83% 17.4 1.60 3.82% 9.7% (4.7%) 34,443.65 12,742.31 "
                "Rest of the Market 8,866 17% 11.1 1.05 2.00% 5.8% 41,915.32 7,044.06")
        self.assertEqual(daily._valuations(text, D("9052.01")),
                         tuple(map(D, ("17.4", "11.1", "3.82", "2.00", "9.7", "5.8"))))
        with self.assertRaisesRegex(ValueError, "market split"):
            daily._valuations(text, D("9052.00"))


class KuwaitPdfReplayTests(TestCase):
    def read_pdf(self, sha):
        path = Path(__file__).resolve().parents[1] / "web/data/research/pdf" / f"{sha}.pdf"
        if not path.is_file():
            self.skipTest("Private Kuwait daily PDF is not cached locally")
        return path.read_bytes()

    def test_same_day_and_reconciled_sector_totals_required(self):
        raw = self.read_pdf("c7f33fc434169ca8c4c3716de3802f4043b79c1372692205bd86da12037a1647")
        with self.assertRaisesRegex(ValueError, "cover date"):
            daily.build_pair(raw, "2026-12-19")
        rows = daily._rows

        def bad_volume(page, text):
            for row in rows(page, text):
                yield row.replace("168,050,536", "168,050,537") if row.startswith("Boursa Kuwait ") else row

        with patch.object(daily, "_rows", bad_volume), self.assertRaisesRegex(ValueError, "Boursa Kuwait totals"):
            daily.build_pair(raw, "2026-12-20")

    def test_flat_market_thin_day_both_languages(self):
        raw = self.read_pdf("c7f33fc434169ca8c4c3716de3802f4043b79c1372692205bd86da12037a1647")
        pair = daily.build_pair(raw, "2026-12-20")
        self.assertEqual(len(pair["en"]), 8)
        self.assertEqual([x["pages"] for x in pair["en"]], [x["pages"] for x in pair["ar"]])
        expected = [
            ("flat at 8,602.22", "60 gainers and 58 losers"), ("Trading was thin.", "less than half"),
            ("Health Care (+1.9%)", "KWD 619"), ("Insurance (+20.5%)", "Technology (+513.0%)", "Automated Systems"),
            ("62%", "45%", "69%"), ("17.4", "11.1", "3.82%", "2.00%", "9.7%", "5.8%"),
            ("Credit Rating & Collection (+8.7%)", "(-5.2%)"), ("27.0mn shares", "16%", "KWD 2.85mn"),
        ]
        for item, phrases in zip(pair["en"], expected):
            for phrase in phrases:
                self.assertIn(phrase, item["text"])
        self.assertIn("تصنيف وتحصيل الأموال", pair["ar"][6]["text"])
        self.assertIn("استقر مؤشر السوق العام عند", pair["ar"][0]["text"])

    def test_other_day_distinct_activity_leaders(self):
        raw = self.read_pdf("67ada9603a68f65a66339e986a315333e34b5ce527c098a764e8a50b823a6ac1")
        pair = daily.build_pair(raw, "2026-12-17")
        self.assertIn("fell 0.2% to 8,600.45", pair["en"][0]["text"])
        self.assertIn("rose 22.2% to KWD 62.0mn", pair["en"][1]["text"])
        self.assertIn("Burgan Bank led by volume", pair["en"][7]["text"])
        self.assertIn("National Bank of Kuwait led by value", pair["en"][7]["text"])
        self.assertIn("بنك برقان", pair["ar"][7]["text"])
