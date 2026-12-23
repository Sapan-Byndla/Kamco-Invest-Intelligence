import copy
import unittest

from collect import upgrade_sectors
from listings import classify
from sectors import CATALOG, primary_sector


class SectorTests(unittest.TestCase):
    def test_bilingual_topics_and_display_order(self):
        cases = [
            ("energy", "Kuwait oil output increases", "ارتفاع إنتاج النفط الكويتي"),
            ("basic-materials", "Investment in steel manufacturing", "زيادة إنتاج الحديد والصلب"),
            ("industrials", "Oman opens new logistics hub", "توسعة شبكة النقل في عمان"),
            ("consumer", "Retail sales rose", "ارتفاع مبيعات التجزئة"),
            ("health-care", "Saudi hospital reports higher earnings", "افتتاح مستشفى في الكويت"),
            ("telecommunications", "5G network expansion", "توسيع شبكة الاتصالات"),
            ("banks", "Consumers switching banks", "بنك برقان يعلن نتائجه المالية"),
            ("insurance", "Health insurance premiums rise", "توسع شركات التأمين الصحي"),
            ("real-estate", "Property developers report record sales", "نمو المبيعات العقارية"),
            ("financial-services", "Investment banking deal fees rise", "ارتفاع أصول صناديق الاستثمار"),
            ("technology", "Data centre investment reaches new high", "نمو سوق الأمن السيبراني"),
            ("utilities", "Solar energy plant begins supplying power", "تشغيل محطة الطاقة الشمسية"),
        ]
        self.assertEqual(list(CATALOG), [s for s, _, _ in cases])
        for sector, en, ar in cases:
            for title in (en, ar):
                with self.subTest(title=title):
                    self.assertEqual(primary_sector(title), sector)

    def test_generic_business_is_eligible_without_counting_as_an_industry(self):
        source = {"allocation_market": "KW", "source_type": "press"}
        for title in ("Kuwait consumer price index indicates lower inflation",
                      "Kuwait approves its annual budget"):
            markets, sector, materiality = classify(title, "", source)
            self.assertEqual(markets, ["KW"])
            self.assertIsNone(sector)
            self.assertGreater(materiality, 0)
        self.assertEqual(classify("Kuwait football matchday preview", "Banks", source), ([], None, 0))

    def test_feed_categories_support_headlines_and_cannot_override_the_subject(self):
        self.assertEqual(primary_sector("Board approves new plan", "التأمين"), "insurance")
        self.assertEqual(primary_sector("Board approves new plan", "insurance banks"), None)
        self.assertEqual(primary_sector("Oil output reaches record", "Utilities"), "energy")
        self.assertIsNone(primary_sector("GDP growth accelerates", "retail"))

    def test_upgrade_preserves_published_membership_and_scores(self):
        rows = {"x": {"title": "Electricity prices in Kuwait", "sector": "energy", "score": 90},
                "y": {"title": "Telecom earnings", "sector": "industry", "score": 85},
                "z": {"title": "Kuwait GDP growth accelerates", "sector": "capital", "score": 82}}
        edition = {"today": ["x", "y", "z"], "duplicateOf": {"copy": "x"}}
        snapshot = {"items": rows, "editions": [copy.deepcopy(edition)]}
        self.assertTrue(upgrade_sectors(snapshot))
        self.assertEqual([r["sector"] for r in rows.values()], ["utilities", "telecommunications", None])
        self.assertEqual([r["score"] for r in rows.values()], [90, 85, 82])
        self.assertEqual(snapshot["editions"], [edition])
        self.assertFalse(upgrade_sectors(snapshot))
