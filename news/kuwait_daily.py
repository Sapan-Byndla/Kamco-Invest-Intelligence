"""Kuwait daily brief. Both languages use the same English bulletin and page numbers."""
import re
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D, InvalidOperation

import pypdfium2 as pdfium

NUMBER = r"\d[\d,]*(?:\.\d+)?"
CHANGE = r"(?:\(\d+(?:\.\d+)?%\)|[+-]?\d+(?:\.\d+)?%)"
THIN_SECTOR_KWD = 10_000
BREADTH_BALANCE_PCT = 5  # Maximum gap as a share of stocks that moved

SECTORS = {
    "Energy": "الطاقة", "Basic Materials": "المواد الأساسية", "Industrials": "الصناعة",
    "Consumer Staples": "السلع الاستهلاكية", "Health Care": "الرعاية الصحية",
    "Consumer Discretionary": "الخدمات الاستهلاكية", "Telecommunications": "الاتصالات",
    "Banks": "البنوك", "Insurance": "التأمين", "Real Estate": "العقار",
    "Financial Services": "الخدمات المالية", "Technology": "التكنولوجيا", "Utilities": "المنافع",
}
# Retain the printed company name when no Arabic alias is known.
AR_COMPANIES = {
    "National Bank of Kuwait": "بنك الكويت الوطني", "Kuwait Finance House": "بيت التمويل الكويتي",
    "Estate Capital Investment": "استيت كابيتال للاستثمار", "Automated Systems": "الأنظمة الآلية",
    "Shamal Az-Zour Al-Oula Power and Water": "شمال الزور الأولى للطاقة والمياه",
    "Credit Rating & Collection": "تصنيف وتحصيل الأموال",
    "Umm Al-Qaiwain General Investments": "أم القيوين للاستثمارات العامة",
    "National Real Estate": "الوطنية العقارية", "Burgan Bank": "بنك برقان",
    "The Energy House": "بيت الطاقة القابضة", "National Petroleum Services": "الوطنية للخدمات البترولية",
    "Mashaer Holding": "مشاعر القابضة", "Kuwait Projects Co.(Holding)": "مشاريع الكويت القابضة",
    "Tamdeen Investment": "التمدين الاستثمارية", "Ajial Real Estate Entertainment": "أجيال العقارية الترفيهية",
    "Burgan Co. for Drilling, Tdg. & Maint.": "برقان لحفر الآبار والتجارة والصيانة",
    "Ekttitab Holding": "اكتتاب القابضة", "Kuwait Foundry": "السكب الكويتية",
    "Al Kout for Industrial Projects": "الكوت للمشاريع الصناعية", "Gulf Franchising": "الامتيازات الخليجية القابضة",
    "Agility (PWC Logistics)": "أجيليتي للمخازن العمومية",
}


def _check(ok, field):
    if not ok:
        raise ValueError(f"Kuwait daily report failed validation ({field})")


def _match(pattern, text, field):
    m = re.search(pattern, text, re.M)
    _check(m, field)
    return m.groups()


def _number(s):
    try:
        n = D(s.strip("()%").replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError("Malformed Kuwait daily number") from exc
    _check(n.is_finite(), "finite number")
    return -n if s.startswith("(") and n else n


def _pct(n):
    return f"{n:+.1f}%" if n else "0.0%"


def _name(s):
    return s.strip().rstrip("* ").removesuffix(" Co.")


@dataclass(frozen=True)
class Stock:
    name: str
    cap: D
    volume: int
    value: int
    page: int


@dataclass(frozen=True)
class Sector:
    name: str
    dtd: D
    ytd: D
    cap: D
    value: int
    stocks: tuple[Stock, ...]
    page: int


def _rows(page, text):
    # The bulletin is rotated. The PDF's raw text lists some company names after
    # the numbers for the entire page. Reunite cells on the same printed line.
    _check(page.get_rotation() == 90, "bulletin orientation")
    cells = []
    for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_TEXT], textpage=text):
        value = obj.extract().strip()
        if value:
            left, bottom, right, _ = obj.get_bounds()
            cells.append(((left + right) / 2, bottom, value))
    row = []
    for top, x, value in sorted(cells):
        if row and top - baseline > 3:  # half the height of the smallest text
            yield " ".join(s for _, s in sorted(row))
            row = []
        if not row:
            baseline = top
        row.append((x, value))
    if row:
        yield " ".join(s for _, s in sorted(row))


def _bulletin(doc, cover, stamp):
    sectors, members, stocks = [], [], []
    for page_no in range(3, len(doc) + 1):
        with closing(doc[page_no - 1]) as page, closing(page.get_textpage()) as text:
            body = " ".join(text.get_text_bounded().split())
            _check(stamp in body and "Boursa Kuwait Daily Bulletin" in body and
                   "Volume (Shrs.) Value (KWD)" in body, f"page {page_no} headings")
            for line in _rows(page, text):
                if line.startswith(("▲", "▼", "═")):
                    issuer, _, data = line[1:].partition(".KW ")
                    fields = data.split()
                    _check(len(fields) == 14, f"stock columns p{page_no}")
                    # P/E, P/BV, yield, beta, close, change, cap, high, low, YTD,
                    # volume, value, turnover and ROE.
                    members.append(Stock(_name(issuer.strip().rsplit(" ", 1)[0]), _number(fields[6]),
                                         int(_number(fields[10])), int(_number(fields[11])), page_no))
                    continue
                label, *cols = line.rsplit(" ", 8)
                if label not in SECTORS and label != "Boursa Kuwait":
                    continue
                _check(len(cols) == 8 and cols[4].strip("()").endswith("%"), label)
                cap, ytd, volume, value = map(_number, cols[3:7])
                market = label == "Boursa Kuwait"
                group = stocks if market else members
                # Each company value is rounded to whole dinars. Share counts are exact.
                _check(group and sum(s.volume for s in group) == volume and
                       abs(sum(s.value for s in group) - value) <= D(len(group) + 1) / 2 and
                       abs(sum(s.cap for s in group) - cap) <= D(len(group) + 1) / 20, label + " totals")
                if market:
                    _check(not members and len(sectors) == len(SECTORS) and
                           {s.name for s in sectors} == SECTORS.keys() and volume > 0 and cap > 0,
                           "market coverage")
                    return sectors, stocks, volume, value, cap, page_no
                daily, annual = _match(rf"^{re.escape(label)} {NUMBER} [▲▼═] ({CHANGE}) {CHANGE} ({CHANGE})",
                                       cover, label)
                _check(_number(annual) == ytd, label + " YTD")
                sectors.append(Sector(label, _number(daily), ytd, cap, int(value), tuple(members), page_no))
                stocks.extend(members)
                members = []
    raise ValueError("Missing Boursa Kuwait total")


def _benchmark(text, label):
    pattern = rf"{label} ({NUMBER}) \(?-?{NUMBER}\)? ({CHANGE}) {CHANGE} ({CHANGE})"
    return tuple(map(_number, _match(pattern, text, label)))


def _valuations(second, premier_close):
    _check("P/E (X) P/BV (X) Yield Beta ROE" in second, "valuation columns")
    premier, rest = _match(r"Subtotal- Premier Market Stocks (.+?) Rest of the Market (.+)", second, "valuation rows")
    a, b = premier.split(), rest.split()
    _check(len(a) == 13 and len(b) >= 8 and _number(a[0]) == premier_close and
           _number(a[5]) + _number(b[1]) == 100, "market split")
    return tuple(map(_number, (a[6], b[2], a[8], b[4], a[9], b[5])))


def _movers(cover):
    pattern = rf"\(KWD\) \(KWD\) Change\s*\n(.+?) {NUMBER} \(?-?{NUMBER}\)? ({CHANGE})"
    rows = re.findall(pattern, cover)
    _check(len(rows) == 2 and _number(rows[0][1]) > 0 > _number(rows[1][1]), "top gainers and losers")
    return [(_name(s), _number(move)) for s, move in rows]


def _fact(text, *pages):
    return {"text": text, "page": pages[0], "pages": sorted(set(pages))}


def _move(n):
    if not n:
        return "was flat"
    return f"{'rose' if n > 0 else 'fell'} {abs(n):.1f}%"


def _ar_index(label, n):
    if not n:
        return f"استقر مؤشر {label}"
    return f"{'ارتفع' if n > 0 else 'انخفض'} مؤشر {label} بنسبة {abs(n):.1f}%"


def _sectors(sectors, ar, company):
    def label(s):
        return SECTORS[s.name] if ar else s.name

    def describe(s, metric):
        return f"{label(s)} ({_pct(metric)})"

    ranked = sorted(sectors, key=lambda s: s.dtd, reverse=True)
    daily = [ranked[0], ranked[1], ranked[-1]]
    first, second, last = [describe(s, s.dtd) for s in daily]
    text = (f"تصدّر قطاعا {first} و{second} أداء الجلسة، وجاء قطاع {last} في المرتبة الأخيرة." if ar else
            f"{first} and {second} led the day, while {last} ranked last.")
    for s in daily:
        if not s.value:
            text += (f" ولم يشهد قطاع {label(s)} تداولات." if ar else f" No shares traded in {label(s)}.")
        elif s.value < THIN_SECTOR_KWD:
            text += (f" وبلغت تداولات قطاع {label(s)} {s.value:,} ديناراً فقط." if ar else
                     f" Just KWD {s.value:,} traded in {label(s)}.")
    # Isolate single-stock moves so a single issuer cannot displace broader leaders.
    broad = sorted((s for s in sectors if len(s.stocks) > 1), key=lambda s: s.ytd, reverse=True)
    _check(len(broad) >= 4, "multi-stock sectors")
    annual = [broad[0], broad[1], broad[-1], broad[-2]]
    a, b, c, d = [describe(s, s.ytd) for s in annual]
    ytd = (f"منذ بداية العام، تصدّر قطاعا {a} و{b} القطاعات متعددة الأسهم، وجاء قطاعا {c} و{d} في ذيل الترتيب." if ar else
           f"Year to date, {a} and {b} led multi-stock sectors, while {c} and {d} trailed.")
    for s in sectors:
        if len(s.stocks) == 1 and (s.ytd >= broad[1].ytd or s.ytd <= broad[-2].ytd):
            stock = company(s.stocks[0].name)
            ytd += (f" ويضم قطاع {describe(s, s.ytd)} سهماً واحداً هو {stock}." if ar else
                    f" {describe(s, s.ytd)} comprises just one stock, {stock}.")
            annual.append(s)
    return [_fact(text, 1, *(s.page for s in daily)), _fact(ytd, 1, *(s.page for s in annual))]


def build_pair(raw: bytes, day: str) -> dict[str, list[dict]]:
    """Read the verified English PDF. Raise ValueError on inconsistent evidence."""
    when = date.fromisoformat(day)
    months = "January February March April May June July August September October November December".split()
    stamp = f"{months[when.month-1]} {when.day}, {when.year}"
    with closing(pdfium.PdfDocument(raw)) as doc:
        _check(len(doc) >= 3, "pages")
        with closing(doc[0]) as page, closing(page.get_textpage()) as text:
            cover = text.get_text_bounded().replace("\r\n", "\n")
        _check("Boursa Kuwait Daily Report" in cover and re.search(rf"^{stamp}\s*$", cover, re.M), "cover date")
        _check("Index DTD DTD MTD YTD" in cover and f"YTD {when.year} YTD {when.year-1}" in cover,
               "daily returns and trading columns")
        with closing(doc[1]) as page, closing(page.get_textpage()) as text:
            second = " ".join(text.get_text_bounded().split())
        _check(stamp in second, "Premier date")
        bulletin = _bulletin(doc, cover, stamp)

    market = _benchmark(cover, "All Share Market Index")
    premier_close, premier, _ = _benchmark(cover, "Premier Market Index")
    _, main, _ = _benchmark(cover, "Main 50 Index")
    up, down, _ = _match(r"Market Breadth (\d+) (\d+) (\d+)", cover, "breadth")
    trading = tuple(map(_number, _match(
        rf"Value Traded \(KWD Mn\) ({NUMBER}) \(?-?{NUMBER}\)? ({CHANGE}) ({NUMBER}) ", cover, "turnover")))
    valuations = _valuations(second, premier_close)
    movers = _movers(cover)
    return {lang: _render(lang == "ar", when, bulletin, (*market, premier, main, up, down), trading, valuations, movers)
            for lang in ("en", "ar")}


def build(raw: bytes, day: str, lang: str = "en") -> list[dict]:
    _check(lang in ("en", "ar"), "language")
    return build_pair(raw, day)[lang]


def _render(ar, when, bulletin, market, trading, valuations, changes):
    sectors, stocks, volume, value, cap, total_page = bulletin
    close, change, ytd, premier, main, up, down = market

    def company(name):
        return AR_COMPANIES.get(name, name) if ar else name

    moving = int(up) + int(down)
    balanced = moving and abs(int(up) - int(down)) * 100 <= BREADTH_BALANCE_PCT * moving
    if ar:
        breadth = "وتقارب عدد الأسهم الرابحة والخاسرة، إذ " if balanced else ""
        summary = (f"{_ar_index('السوق العام', change)} {'إلى' if change else 'عند'} {close:,.2f} نقطة ({_pct(ytd)} منذ بداية العام). "
                   f"و{_ar_index('السوق الأول', premier)} و{_ar_index('رئيسي 50', main)}. {breadth}ارتفع {up} سهماً وتراجع {down}.")
    else:
        breadth = "Breadth was balanced, with" if balanced else "There were"
        summary = (f"The All Share {_move(change)} {'to' if change else 'at'} {close:,.2f} ({_pct(ytd)} YTD). "
                   f"The Premier index {_move(premier)} and the Main 50 {_move(main)}. {breadth} {up} gainers and {down} losers.")
    traded, delta, avg = trading
    _check(abs(value / 1_000_000 - traded) <= D("0.05") and avg > 0, "turnover vs bulletin")
    if traded < avg / 2:
        comp = "أقل من نصف" if ar else "less than half"
    elif traded == avg:
        comp = "ما يعادل" if ar else "in line with"
    elif traded < avg:
        comp = "أقل من" if ar else "below"
    else:
        comp = "أعلى من" if ar else "above"
    turnover = (
        f"بلغت قيمة التداول {traded:,.1f} مليون دينار ({_pct(delta)} مقارنة بالجلسة السابقة)، {comp} المتوسط اليومي لعام {when.year} البالغ {avg:,.1f} مليون دينار." if ar else
        f"Value traded {_move(delta)} {'to' if delta else 'at'} KWD {traded:,.1f}mn, {comp} the {when.year} daily average of KWD {avg:,.1f}mn."
    )
    if traded < avg / 2:
        turnover = ("كانت التداولات ضعيفة. " if ar else "Trading was thin. ") + turnover
    facts = [_fact(summary, 1), _fact(turnover, 1, total_page), *_sectors(sectors, ar, company)]
    banks = next(s for s in sectors if s.name == "Banks")
    top = sorted(stocks, key=lambda s: s.cap, reverse=True)[:10]
    bank, pair, ten = [f"{n * 100 / cap:.0f}%" for n in
                       (banks.cap, sum(s.cap for s in top[:2]), sum(s.cap for s in top))]
    first, second_name = [company(s.name) for s in top[:2]]
    concentration = (
        f"مثّلت البنوك {bank} من القيمة السوقية، وشكّل {first} و{second_name} معاً نحو {pair}، وبلغت حصة أكبر عشر شركات {ten}." if ar else
        f"Banks accounted for {bank} of market cap. {first} and {second_name} together represented about {pair}, and the top ten companies {ten}."
    )
    facts.append(_fact(concentration, 1, banks.page, *(s.page for s in top), total_page))
    pe, pe2, div, div2, roe, roe2 = valuations
    valuation = (
        f"بلغ مضاعف الربحية في السوق الأول {pe:.1f} مرة مقابل {pe2:.1f} لبقية السوق، وعائد التوزيعات {div:.2f}% مقابل {div2:.2f}%، والعائد على حقوق المساهمين {roe:.1f}% مقابل {roe2:.1f}%." if ar else
        f"The Premier Market’s P/E was {pe:.1f} versus {pe2:.1f} for the rest of the market. Dividend yields were {div:.2f}% versus {div2:.2f}% and ROE was {roe:.1f}% versus {roe2:.1f}%."
    )
    facts.append(_fact(valuation, 2))
    (winner, gain), (loser, loss) = changes
    movers = (
        f"تصدّر سهم {company(winner)} الرابحين ({_pct(gain)})، وسجّل سهم {company(loser)} أكبر تراجع ({_pct(loss)})." if ar else
        f"{winner} ({_pct(gain)}) was the top gainer and {loser} ({_pct(loss)}) the top loser."
    )
    facts.append(_fact(movers, 1))
    v, w = max(stocks, key=lambda s: s.volume), max(stocks, key=lambda s: s.value)
    qty, share, amount = f"{v.volume/1e6:,.1f}", f"{100*v.volume/volume:.0f}%", f"{w.value/1e6:,.2f}"
    if ar:
        activity = f"تصدّر سهم {company(v.name)} التداولات بحجم {qty} مليون سهم، نحو {share} من إجمالي الكمية."
        activity += (" وتصدّر أيضاً" if v == w else f" وتصدّر سهم {company(w.name)}") + f" التداولات بالقيمة عند {amount} مليون دينار."
    elif v == w:
        activity = f"{v.name} led both volume ({qty}mn shares, about {share} of the market) and value (KWD {amount}mn)."
    else:
        activity = f"{v.name} led by volume ({qty}mn shares, about {share} of the market). {w.name} led by value at KWD {amount}mn."
    facts.append(_fact(activity, 1, v.page, w.page, total_page))
    return facts
