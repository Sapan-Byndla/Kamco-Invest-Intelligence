"""Primary business sector for Market News. Keys also drive the bilingual reader."""
import json
import re
import unicodedata
from pathlib import Path

CATALOG = json.loads((Path(__file__).resolve().parents[1] / "web/lib/sectors.json").read_text())
SCHEMA_VERSION = 1


def normalise(value):
    value = unicodedata.normalize("NFKC", value or "").casefold()
    value = re.sub(r"[\u064b-\u065f\u0670\u0640]", "", value)
    return re.sub("[أإآٱ]", "ا", value)


# Unambiguous activity or issuer names. Generic deal language alone does not
# identify the issuer's industry. On cross-sector stories, favour the first
# specific subject in the headline, then use feed categories for an unmatched title.
PATTERNS = {
    "energy": (
        r"\b(?:energy|crude|oil|gas|lng|lpg|opec|petroleum|refiner\w*|oilfield\w*|drilling|fuel prices?"
        r"|hydrocarbon\w*|aramco|adnoc|kpc)\b|نفط|بترول|الغاز|اوبك|ارامكو|ادنوك|الطاقة"
    ),
    "basic-materials": (
        r"\b(?:mining|minerals?|metals?|steel|alumin(?:i)?um|copper|silver prices?|gold mining|lithium"
        r"|quarries|chemicals?|iron ore|cement|fertili[sz]ers?|petrochemicals?|phosphates?|gold prices?"
        r"|bullion|ma['’]?aden|sabic)\b|التعدين|المعادن|الحديد|الصلب|النحاس|الاسمنت|الالمنيوم|الالومنيوم"
        r"|البتروكيماو|الاسمدة|الفوسفات|اسعار الذهب|سابك"
    ),
    "industrials": (
        r"\b(?:industr(?:ial(?:s)?|y|ies)|manufactur\w*|factor(?:y|ies)|aviation|airlines?|airports?"
        r"|aerospace|aircraft|jets?|shipbuilding|maritime|shipping|freight|railways?|logistics?"
        r"|transport(?:ation)?|infrastructure|construction|machinery|seaports?|roads?|marine transport"
        r"|al seer marine|logistique|portuaire)\b|الصناع|صناعي|التصنيع|المصانع|مصنع|الطيران|المطار|مطارات"
        r"|النقل|اللوجست|الشحن|موانئ|سكك حديد|البنية التحتية|الانشا[ءئ]|المقاولات"
    ),
    "consumer": (
        r"\b(?:retail\w*|supermarkets?|grocer\w*|almarai|modern mills|agribusiness|poultry|restaurants?"
        r"|food|dairy|beverages?|tourism|hotels?|hospitality|automakers?|automotive|carmakers?"
        r"|electric (?:vehicles?|cars?)|evs?|byd|geely|denza|xpeng|volvo|tesla"
        r"|shopping malls?|luxury goods|entertainment|e[- ]commerce)\b|التجزئة|المراعي|الدواجن|الخبز"
        r"|الاغذية|الالبان|المطاعم|الفنادق|الضيافة|السياح|السيارات|مراكز التسوق|التجارة الالكترونية"
        r"|الترفيه"
    ),
    "health-care": (
        r"\b(?:health\s?care|hospitals?|pharma\w*|medicines?|health sector|medical|clinics?|biotech\w*"
        r"|vaccines?|health ministr\w*|ministry of health)\b|الرعاية الصحية|الصحة العامة|القطاع الصحي"
        r"|وزارة الصحة|المستشف|مستشف|الادوية|الدواء|الطبي[ةب]|الصيدل|اللقاح"
    ),
    "telecommunications": (
        r"\b(?:telecom\w*|telcos?|broadband|5g|mobile network\w*|mobile operator\w*|ooredoo|etisalat|stc"
        r"|omantel|zain)\b|الاتصالات|اتصالات|الجيل الخامس|النطاق العريض|عمانتل|اوريدو|(?:^|\s)زين(?:\s|$)"
    ),
    "banks": (
        r"\b(?:banks?|banking|lenders?|nbk|kfh|burgan bank|qnb|adcb|adib|al rajhi|banques?|bancaire)\b"
        r"|بنك|البنوك|المصارف|مصرف|بيت التمويل الكويتي"
    ),
    "insurance": (
        r"\b(?:(?:health|medical|life|motor|credit) insurance|insurance|insurers?|reinsur\w*|takaful"
        r"|underwriters?)\b|تامين|التكافل"
    ),
    "real-estate": (
        r"\b(?:real estate|reits?|realty|housing|properties|property (?:developers?|markets?|sales|units?"
        r"|fund)|residential|mortgages?|house prices?|rental affordability|bin saedan real estate|immobilier\w*|emaar|aldar)\b|عقار|الاسكان"
        r"|الايجار|السكني|التمويل العقاري|التطوير العمراني"
    ),
    "financial-services": (
        r"\b(?:financial services|financial technology|investment bank\w*|instapay|asset manage\w*"
        r"|investment (?:funds?|firms?|compan(?:y|ies)|advis[eo]rs?)|fund manage\w*|brokerage\w*|broker[- ]dealers?"
        r"|stock exchanges?|stock markets?|share prices?|capital markets?|equities|stocks|bond (?:market"
        r"|issuance|yields?)|sukuk|fintech|digital payments?|private equity|mutual funds?"
        r"|wealth manage\w*|kamco|boursa|bourse|tadawul)\b|الخدمات المالية|ادارة الاصول"
        r"|الصناديق الاستثمارية|صناديق الاستثمار|صندوق استثمار|الوساطة المالية|اسواق المال|البورصة|بورصة"
        r"|البورصات|الاوراق المالية|انستا باي|الاسهم|السندات|الصكوك|التكنولوجيا المالية|المدفوعات|كامكو"
    ),
    "technology": (
        r"\b(?:technolog\w*|tech|software|semiconductors?|microchips?|chipmakers?|cyber\s?security"
        r"|artificial intelligence|ai|cloud computing|data cent(?:er|re)s?|digital transformation"
        r"|digital economy|zaintech|nvidia|microsoft|samsung|google|openai|anthropic|cloud services)\b|التقني[ةا]|تقنية|تكنولوجي|البرمجي"
        r"|الذكاء الاصطناعي|الامن السيبراني|اشباه الموصلات|مراكز البيانات|مركز بيانات|الحوسبة"
        r"|التحول الرقمي|الاقتصاد الرقمي"
    ),
    "utilities": (
        r"\b(?:utilit(?:y|ies)|electricity|electric grid|grid (?:investment|operator)|(?:solar|wind"
        r"|renewable) (?:energy|power)|power (?:grid|generation|plant|station|utility|supply|project)"
        r"|solar (?:power|plant|farm|park)|wind farms?|renewables|desalination|irrigation|wastewater"
        r"|water (?:supply|treatment|utility|distribution)|dewa|acwa power)\b|الكهرباء|كهربائي|محط(?:ة"
        r"|ات) (?:الطاقة|طاقة)|الطاقة (?:الشمسية|الكهربائية)|الطاقة المتجددة|تحلية المياه|الصرف الصحي"
        r"|توزيع المياه|مياه الشرب|الربط الكهربائي|المرافق العامة"
    ),
}
# On an equal starting word, prefer the longer, more specific match.
RULES = {key: re.compile(PATTERNS[key]) for key in CATALOG}
LABELS = {normalise(label): sector for sector, labels in CATALOG.items() for label in labels.values()}
MACRO = re.compile(r"\b(?:gdp|inflation|economic growth|consumer price(?:s| index)?|monetary policy|policy rate|federal reserve)\b"
                   r"|الناتج المحلي|التضخم|اسعار المستهلك|السياسة النقدية")
GENERAL_BUSINESS = re.compile(MACRO.pattern + r"|invest|markets?|financ|econom|économ|dividend|inflation|trade|commerce|\bgdp\b|bonds?|tariff|monetary|interest rates?|policy rate|budget|export|production|acqui[rs]|merger|earnings|profits?|contracts?|revenues?|tenders?|deal\b(?! with)|gross domestic|balance|croissance|investiss|prix"
                              r"|اقتصاد|استثمار|الفائدة|التضخم|النمو|نمو|الناتج|تداول|ميزانية|انتاج|صادرات|ارباح|استحواذ|عقد|ايرادات|تمويل|مناقصة|مشروع|اسواق")


def primary_sector(title, tags=""):
    for is_tag, value in ((False, title), (True, tags)):
        text = normalise(value)
        if text in LABELS:
            return LABELS[text]
        is_macro = bool(MACRO.search(text))
        text = re.sub(r"\b(?:consumer prices?(?: index)?|west bank|river bank)\b|اسعار المستهلك", "", text)
        matches = []
        for sector, rule in RULES.items():
            match = rule.search(text)
            if match:
                matches.append((match.start(), -len(match[0]), sector))
        if matches:
            if is_tag and len(matches) > 1:
                return None
            return min(matches)[2]
        if re.search(r"\bconsumers?\b|الاستهلاك|المستهلك", text) and not is_macro:
            return "consumer"
        if is_macro:
            return None
    return None
