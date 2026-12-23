"""Offline extraction and rendering tests, independent of the production PDF cache."""
import re
import unittest
from unittest.mock import patch

import market_performance as market
import mena_daily as mena


DAY = "2026-12-21"


def cover(changes=None):
    labels = market.COVER | mena.EXTRA
    data = {
        "sa": "9,957.83 1.3% (5.1%)",
        "kw-all": "8,602.22 0.0% (3.4%)",
        "kw-premier": "9,052.01 (0.1%) (4.7%)",
        "kw-main50": "9,542.30 0.6% 9.8%",
        "adx": "10,160.01 (0.7%) 1.7%",
        "dfm": "6,863.30 (0.0%) 13.5%",
        "nasdaq-dubai": "5,716.29 (0.7%) 17.8%",
        "qa": "10,475.32 0.4% (2.7%)",
        "bh": "1,798.10 0.4% (13.0%)",
        "om": "7,403.59 (0.5%) 26.2%",
        "eg": "50,302.88 0.6% 20.3%",
        "jo": "4,098.78 (0.1%) 13.5%",
        "tn": "19,373.72 (0.3%) 44.0%",
        "ma": "16,153.36 (0.1%) (14.3%)",
        "us": "7,301.33 1.5% 6.7%",
        "nasdaq": "24,888.18 1.9% 7.1%",
        "stoxx": "643.73 1.1% 8.7%",
        "em": "1,457.46 0.5% 3.8%",
        "brent": "90.02 0.4% 47.9%",
        "gas": "3.57 (1.0%) (24.1%)",
        "gold": "3,657.58 (1.0%) (15.3%)",
        "silver": "42.88 (1.2%) (40.2%)",
        "bitcoin": "46,384.13 (1.7%) (47.1%)",
        "usd": "106.29 0.2% 8.11%",
    } | (changes or {})
    lines = ["MENA Markets Daily Report", "Benchmark Index Value DTD\nChange YTD %\n2026 2025 % Change"]
    lines.extend(f"{labels[k]} {v} 99.9%" for k, v in data.items())
    return "\n".join(lines + ["December 21, 2026"])


def details(venue, unit, amount, change):
    return (f"{venue} Daily Report December 20, 2026\nToday's DTD DTD\n"
            f"Value Chg % Chg YTD-26 YTD-25\nValue Traded ({unit} Mn) {amount} 123 {change} 456 789\n")


def issue(changes=None):
    return {
        1: cover(changes),
        2: details("Boursa Kuwait", "KWD", "38.8", "(37.4%)"),
        3: details("Saudi Tadawul", "SAR", "2,287.5", "(44.5%)") +
           "No. of Trades 123 456 789\nFlynas Co. 40.40 (1.4%) 248 21 8\nPrice Volume Price Daily Value\nMarket Breadth",
        4: details("Dubai Financial Market", "AED", "948.8", "31.1%"),
        6: details("Abu Dhabi Securities Exchange", "AED", "2,253.0", "46.8%"),
    }


def run_pair(pages, day=DAY):
    with patch.object(mena, "pdfium_pages", return_value=pages.items()) as parse:
        result = mena.build_pair(b"PDF", day)
        parse.assert_called_once_with(b"PDF")
        return result


class BriefTests(unittest.TestCase):
    def test_eight_matched_findings_per_language(self):
        pair = run_pair(issue())
        en, ar = pair["en"], pair["ar"]
        self.assertEqual([item["lead"] for item in en], [
            "Saudi Arabia", "Kuwait", "The UAE", "Elsewhere in MENA", "Year to date",
            "Global equities", "Energy", "Other assets"])
        self.assertEqual([item["pages"] for item in en], [[1, 3], [1, 2], [1, 4, 6]] + [[1]] * 5)
        expected = [
            ("led the GCC", "1.3% to 9,957.83", "248 gainers against 21 losers", "fell 44.5% to SAR 2.29bn", "down 5.1% YTD"),
            ("flat at 8,602.22", "Premier index fell 0.1%", "Main 50 rose 0.6%", "fell 37.4% to KWD 38.8mn"),
            ("both down 0.7%", "Dubai flat", "Abu Dhabi (+46.8%)", "Dubai (+31.1%)"),
            ("Egypt (+0.6%)", "Qatar (+0.4%)", "Oman (-0.5%)", "Morocco (-0.1%)"),
            ("Tunisia (+44.0%), Oman (+26.2%) and Egypt (+20.3%)", "Morocco (-14.3%) and Bahrain (-13.0%)"),
            ("S&P 500 up 1.5%", "Nasdaq up 1.9%", "Stoxx 600 up 1.1%", "Emerging Markets Index rose 0.5%"),
            ("Brent rose 0.4% to $90.02", "natural gas fell 1.0%", "-24.1% YTD"),
            ("gold down 1.0%", "Bitcoin down 1.7%", "-47.1% YTD", "dollar index rose 0.2% to 106.29"),
        ]
        for left, right, phrases in zip(en, ar, expected, strict=True):
            for phrase in phrases:
                self.assertIn(phrase, left["text"])
            for row in (left, right):
                self.assertTrue(row["text"].startswith(row["lead"]))
                self.assertEqual(row["page"], 1)
                self.assertNotIn("99.9%", row["text"])
                self.assertNotIn("-0.0%", row["text"])
            self.assertNotRegex(right["text"], "[a-zA-Z]")
            self.assertEqual(right["pages"], left["pages"])
            self.assertEqual(re.findall(r"\d+", right["text"]), re.findall(r"\d+", left["text"]))

    def test_changes_in_direction_leadership_and_page_order(self):
        pages = issue({"sa": "9,750.13 (1.6%) 7.1%", "brent": "85.00 (1.1%) 40.0%",
                       "eg": "50,321 0.0% (21.3%)", "stoxx": "611.12 (0.2%) 7.7%"})
        pages[5] = pages.pop(6)
        pages[3] = pages[3].replace("248 21 8", "24 244 9").replace("(44.5%)", "12.0%")
        data = run_pair(pages)["en"]
        self.assertIn("largest GCC decline", data[0]["text"])
        self.assertIn("up 7.1% YTD", data[0]["text"])
        self.assertIn("24 gainers against 244 losers", data[0]["text"])
        self.assertIn("Turnover rose 12.0%", data[0]["text"])
        self.assertEqual(data[2]["pages"], [1, 4, 5])
        self.assertIn("Egypt (0.0%) held steady", data[3]["text"])
        self.assertIn("Nasdaq Dubai (+17.8%) lead", data[4]["text"])
        self.assertIn("Egypt (-21.3%) and Morocco", data[4]["text"])
        self.assertIn("Global equities were mixed", data[5]["text"])
        self.assertIn("Energy declined", data[6]["text"])

    def test_ties_dont_create_false_leadership(self):
        pages = issue({k: "100.00 0.2% 1.0%" for k in mena.REGION})
        data = run_pair(pages)["en"]
        self.assertNotIn("led", data[0]["text"])
        self.assertIn("same return (+1.0%)", data[4]["text"])

    def test_no_fabrication_on_missing_or_unverified_detail(self):
        pages = issue()
        pages[3] = pages[3].replace("Market Breadth", "Unknown")
        pages[2] = pages[2].replace("KWD", "AED")
        pages[6] = pages[6].replace("December 20", "December 22")
        pages.pop(4)
        with self.assertLogs(level="WARNING"):
            data = run_pair(pages)["en"]
        self.assertNotIn("gainers", data[0]["text"])
        self.assertIn("SAR", data[0]["text"])
        for row in data[1:3]:
            self.assertNotIn("Turnover", row["text"])
            self.assertEqual(row["pages"], [1])

    def test_invalid_or_ambiguous_cover_rejected(self):
        with self.assertRaises(ValueError):
            run_pair(issue(), "2026-12-20")
        good = cover()
        for bad in (good.replace("DTD", "MTD"), good.replace("NASDAQ Composite", "NASDAQ 100"),
                    good + "\nOil Brent 100.2 1.2% 3.4% 4.5%"):
            with self.assertRaises(ValueError):
                run_pair({1: bad})


if __name__ == "__main__":
    unittest.main()
