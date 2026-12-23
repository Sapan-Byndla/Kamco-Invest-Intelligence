"""Eight grounded findings in either language from the same English MENA issue."""
import logging
import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

import market_performance as market
from report_summary import pdfium_pages


# Compare the principal benchmark on each exchange, avoiding Kuwait subindices.
GCC = ("kw-all", "sa", "dfm", "nasdaq-dubai", "adx", "qa", "bh", "om")
ELSEWHERE = ("eg", "qa", "bh", "om", "tn", "jo", "ma")
REGION = GCC + ("eg", "tn", "jo", "ma")
NAMES = {
    "sa": ("Saudi Arabia", "السعودية"), "kw-all": ("Kuwait", "الكويت"),
    "dfm": ("Dubai", "دبي"), "nasdaq-dubai": ("Nasdaq Dubai", "ناسداك دبي"),
    "adx": ("Abu Dhabi", "أبوظبي"), "qa": ("Qatar", "قطر"), "bh": ("Bahrain", "البحرين"),
    "om": ("Oman", "عُمان"), "eg": ("Egypt", "مصر"), "jo": ("Jordan", "الأردن"),
    "tn": ("Tunisia", "تونس"), "ma": ("Morocco", "المغرب"),
}
EXTRA = {
    "em": "Emerging Markets MSCI EM Index",
    "nasdaq": "U.S.A NASDAQ Composite",
    "stoxx": "Europe DJ Stoxx 600",
    "gas": "Natural Gas NYMEX Natural Gas (USD/MMBtu)",
    "usd": "USD USD vs. World Currencies Basket",
}
REQUIRED = REGION + ("kw-premier", "kw-main50", "us", "brent", "gold", "silver", "bitcoin")


@dataclass(frozen=True)
class Trading:
    page: int
    millions: Decimal
    change: Decimal
    breadth: tuple[int, int] | None = None


def saudi_breadth(text):
    # Three integers under the up, down and unchanged icons, adjacent to the
    # last loser in PDFium text order. Exclude chart ticks and stock volumes.
    if "Market Breadth" in text:
        block = text.partition("No. of Trades")[2]
        matches = re.findall(r"\b(\d{1,3}) (\d{1,3}) (\d{1,3}) Price Volume Price Daily Value\b", block)
        if len(matches) == 1 and sum(map(int, matches[0])) > 0:
            return int(matches[0][0]), int(matches[0][1])
    logging.warning("Omitting unverified Saudi market breadth")
    return None


def trading(pages, day, key):
    venue, currency = market.VENUES[key]
    try:
        number, text = market.venue_page(pages, venue)
        info, change = market.trading_details(text, venue, currency, day)
        normalized = " ".join(text.split())
        header = normalized.partition("Value Traded (")[0][-440:]
        if "Today's DTD DTD" not in header or "Value Chg % Chg YTD" not in header:
            raise ValueError("Unrecognized daily turnover columns")
        millions = market.decimal_field(info["traded"])
        if "'000" in info["unit"]:
            millions /= 1000
        breadth = saudi_breadth(normalized) if key == "sa" else None
        return Trading(number, millions, change, breadth)
    except ValueError as exc:
        # Exchanges can omit a detail page on holidays. Keep the verified
        # cover result and never fill gaps from a different trading session.
        logging.warning("Omitting %s trading details for %s: %s", venue, day, exc)
        return None


def finding(lead, text, *trades):
    pages = sorted({1, *(trade.page for trade in trades if trade)})
    return {"page": 1, "pages": pages, "lead": lead, "text": lead + text}


def trend(values):
    """Index into four-way phrasing using reported precision, including (0.0%)."""
    low, high = min(values), max(values)
    return 0 if low == high == 0 else 1 if low >= 0 else 2 if high <= 0 else 3


def ar_move(subject, value, level=None, *, feminine=False):
    verb = ("ارتفع" if value > 0 else "انخفض" if value < 0 else "استقر") + ("ت" if feminine else "")
    phrase = f"{verb} {subject}"
    if value:
        phrase += f" بنسبة {abs(value)}%"
    if level:
        phrase += f" {'إلى' if value else 'عند'} {level}"
    return phrase


class Brief:
    def __init__(self, quotes, trades, ar):
        self.q = quotes
        self.trades = trades
        self.ar = ar

    def signed(self, value):
        pct = f"{value:+}%" if value else f"{abs(value)}%"
        # Keep explicit signs to the left of numbers in the Arabic reader.
        return f"\u2066{pct}\u2069" if self.ar else pct

    @staticmethod
    def move(value, level=None, *, short=False):
        if not value:
            return ("flat" if short else "was flat") + (f" at {level}" if level else "")
        verb = ("up" if value > 0 else "down") if short else ("rose" if value > 0 else "fell")
        return f"{verb} {abs(value)}%" + (f" to {level}" if level else "")

    def turnover(self, trade, saudi):
        if not trade:
            return ""
        billions = trade.millions >= 1000
        amount = ((trade.millions / 1000).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
                  if billions else trade.millions)
        if self.ar:
            currency = "ريال سعودي" if saudi else "دينار كويتي"
            level = f"{amount} {'مليار' if billions else 'مليون'} {currency}"
            return f" و{ar_move('قيمة التداول', trade.change, level, feminine=True)}."
        level = f"{'SAR' if saudi else 'KWD'} {amount}{'bn' if billions else 'mn'}"
        return f" Turnover {self.move(trade.change, level)}."

    def saudi(self):
        q, trade = self.q["sa"], self.trades["sa"]
        level = f"{q.level:,}"
        others = [self.q[key].dtd for key in GCC if key != "sa"]
        first = q.dtd > max(0, *others)
        last = q.dtd < min(0, *others)
        if self.ar:
            rank = " تصدّرت مكاسب الخليج، إذ " if first else " سجّلت أكبر تراجع خليجياً، إذ " if last else "، "
            text = rank + ar_move("مؤشر تاسي", q.dtd, level + " نقطة")
            if trade and trade.breadth:
                up, down = trade.breadth
                text += f"، مع ارتفاع {up} سهماً وتراجع {down} سهماً"
            text += "." + self.turnover(trade, True)
            return finding("السعودية", f"{text} وبلغ عائد المؤشر منذ بداية العام {self.signed(q.ytd)}.", trade)
        rank = (" led the GCC, with TASI " if first else " saw the largest GCC decline, with TASI "
                if last else "’s TASI ")
        text = rank + self.move(q.dtd, level, short=first or last)
        if trade and trade.breadth:
            up, down = trade.breadth
            text += f"{' and' if first or last else ', with'} {up} gainers against {down} losers"
        text += "." + self.turnover(trade, True)
        ytd = f"{'up' if q.ytd > 0 else 'down'} {abs(q.ytd)}%" if q.ytd else "flat"
        return finding("Saudi Arabia", f"{text} The index is {ytd} YTD.", trade)

    def kuwait(self):
        q, trade = self.q["kw-all"], self.trades["kw-premier"]
        premier, main = self.q["kw-premier"].dtd, self.q["kw-main50"].dtd
        close, ytd = f"{q.level:,}", self.signed(q.ytd)
        if self.ar:
            text = (f"، {ar_move('مؤشر السوق العام', q.dtd, close + ' نقطة')} "
                    f"({ytd} منذ بداية العام). و{ar_move('مؤشر السوق الأول', premier)}، "
                    f"و{ar_move('مؤشر السوق الرئيسي 50', main)}.")
            return finding("الكويت", text + self.turnover(trade, False), trade)
        link = "and" if premier * main > 0 else "while"
        text = (f"’s All Share {self.move(q.dtd, close)} ({ytd} YTD). "
                f"The Premier index {self.move(premier)} {link} the Main 50 {self.move(main)}.")
        return finding("Kuwait", text + self.turnover(trade, False), trade)

    def uae(self):
        adx, nasdaq, dfm = (self.q[key].dtd for key in ("adx", "nasdaq-dubai", "dfm"))
        a, d = self.trades["adx"], self.trades["dfm"]
        tone = trend([adx, nasdaq, dfm])
        if self.ar:
            pair = (ar_move("مؤشرا أبوظبي وناسداك دبي", adx) if adx == nasdaq
                    else f"{ar_move('مؤشر أبوظبي', adx)}، و{ar_move('مؤشر ناسداك دبي', nasdaq)}")
            text = f"، {pair}، و{ar_move('مؤشر دبي', dfm)}."
            if a and d and a.change * d.change > 0:
                verb = "ارتفعت" if a.change > 0 else "انخفضت"
                text += f" و{verb} قيمة التداول بنسبة {abs(a.change)}% في أبوظبي و{abs(d.change)}% في دبي."
            else:
                for name, trade in (("أبوظبي", a), ("دبي", d)):
                    if trade:
                        text += f" و{ar_move('قيمة التداول في ' + name, trade.change, feminine=True)}."
            return finding("الإمارات", text, a, d)
        mood = ("was flat", "advanced", "weakened", "was mixed")[tone]
        pair = (f"Abu Dhabi and Nasdaq Dubai both {self.move(adx, short=True)}" if adx == nasdaq
                else f"Abu Dhabi {self.move(adx, short=True)}, Nasdaq Dubai {self.move(nasdaq, short=True)}")
        text = f" {mood}, with {pair} and Dubai {self.move(dfm, short=True)}."
        if a and d and a.change * d.change > 0:
            verb = "rose" if a.change > 0 else "fell"
            text += f" Turnover {verb} in Abu Dhabi ({self.signed(a.change)}) and Dubai ({self.signed(d.change)})."
        elif a or d:
            clauses = [f"{self.move(t.change)} in {name}" for name, t in (("Abu Dhabi", a), ("Dubai", d)) if t]
            text += " Turnover " + " and ".join(clauses) + "."
        return finding("The UAE", text, a, d)

    def markets(self, keys, *, ytd=False):
        entries = []
        for key in keys:
            pct = self.q[key].ytd if ytd else self.q[key].dtd
            entries.append(f"{NAMES[key][self.ar]} ({self.signed(pct)})")
        if self.ar:
            return " و".join(entries)
        return ", ".join(entries[:-1]) + " and " + entries[-1] if len(entries) > 1 else entries[0]

    def elsewhere(self):
        def move(k):
            return self.q[k].dtd

        winners = sorted((k for k in ELSEWHERE if move(k) > 0), key=move, reverse=True)
        losers = sorted((k for k in ELSEWHERE if move(k) < 0), key=move)
        flat = [k for k in ELSEWHERE if not move(k)]
        parts = []
        for keys, en, ar in ((winners, "gained", "ارتفع"), (losers, "fell", "تراجع"), (flat, "held steady", "استقر")):
            if keys:
                names = self.markets(keys)
                prefix = f"{ar} مؤشر" if len(keys) == 1 else f"{ar}ت مؤشرات"
                parts.append(f"{prefix} {names}" if self.ar else f"{names} {en}")
        if self.ar:
            return finding("في بقية أسواق المنطقة", "، " + "، و".join(parts) + ".")
        return finding("Elsewhere in MENA", ", " + ", while ".join(parts[:2]) +
                       (", and " + parts[2] if len(parts) == 3 else "") + ".")

    def annual(self):
        ordered = sorted(REGION, key=lambda k: self.q[k].ytd)
        # Do not imply a ranking between identical rounded returns.
        returns = sorted({self.q[k].ytd for k in ordered})
        if len(returns) == 1:
            value = self.signed(returns[0])
            if self.ar:
                return finding("منذ بداية العام", f"، سجلت جميع مؤشرات المنطقة العائد نفسه ({value}).")
            return finding("Year to date", f", all regional benchmarks have the same return ({value}).")
        high, low = self.q[ordered[-3]].ytd, self.q[ordered[1]].ytd
        if high <= low:
            high, low = returns[-1], returns[0]
        leaders = [k for k in reversed(ordered) if self.q[k].ytd >= high]
        laggards = [k for k in ordered if self.q[k].ytd <= low]
        top, bottom = self.markets(leaders, ytd=True), self.markets(laggards, ytd=True)
        if self.ar:
            return finding("منذ بداية العام", f"، سُجّلت أقوى العوائد في {top}، وأضعفها في {bottom}.")
        lead = "leads" if len(leaders) == 1 else "lead"
        trail = "trails" if len(laggards) == 1 else "trail"
        return finding("Year to date", f", {top} {lead} the region. {bottom} {trail}.")

    def equities(self):
        sp, nasdaq, stoxx, em = (self.q[key].dtd for key in ("us", "nasdaq", "stoxx", "em"))
        tone = trend([sp, nasdaq, stoxx, em])
        if self.ar:
            return finding("الأسهم العالمية", f"، {ar_move('مؤشر ستاندرد آند بورز 500', sp)}، "
                           f"و{ar_move('ناسداك', nasdaq)}، و{ar_move('ستوكس 600', stoxx)}. "
                           f"و{ar_move('مؤشر إم إس سي آي للأسواق الناشئة', em)}.")
        mood = ("were flat", "advanced", "fell", "were mixed")[tone]
        return finding("Global equities", f" {mood}, with the S&P 500 {self.move(sp, short=True)}, "
                       f"Nasdaq {self.move(nasdaq, short=True)} and Stoxx 600 {self.move(stoxx, short=True)}. "
                       f"The MSCI Emerging Markets Index {self.move(em)}.")

    def energy(self):
        brent, gas = self.q["brent"], self.q["gas"]
        b, g = self.signed(brent.ytd), self.signed(gas.ytd)
        if self.ar:
            return finding("الطاقة", f"، {ar_move('خام برنت', brent.dtd, brent.level)} "
                           f"دولاراً ({b} منذ بداية العام)، و{ar_move('الغاز الطبيعي', gas.dtd)} "
                           f"({g} منذ بداية العام).")
        mood = ("was flat", "advanced", "declined", "was mixed")[trend([brent.dtd, gas.dtd])]
        link = "and" if brent.dtd * gas.dtd > 0 else "while"
        return finding("Energy", f" {mood}. Brent {self.move(brent.dtd, f'${brent.level}')} ({b} YTD), "
                       f"{link} natural gas {self.move(gas.dtd)} ({g} YTD).")

    def assets(self):
        gold, silver, btc, usd = (self.q[key] for key in ("gold", "silver", "bitcoin", "usd"))
        ytd = self.signed(btc.ytd)
        if self.ar:
            return finding("أصول أخرى", f"، {ar_move('الذهب', gold.dtd)}، و{ar_move('الفضة', silver.dtd, feminine=True)}، "
                           f"و{ar_move('البيتكوين', btc.dtd)} ({ytd} منذ بداية العام). "
                           f"و{ar_move('مؤشر الدولار', usd.dtd, usd.level)}.")
        mood = ("were flat", "advanced", "weakened", "were mixed")[trend([gold.dtd, silver.dtd, btc.dtd])]
        return finding("Other assets", f" {mood}, with gold {self.move(gold.dtd, short=True)}, silver "
                       f"{self.move(silver.dtd, short=True)} and Bitcoin {self.move(btc.dtd, short=True)} "
                       f"({ytd} YTD). The dollar index {self.move(usd.dtd, str(usd.level))}.")

    def findings(self):
        return [self.saudi(), self.kuwait(), self.uae(), self.elsewhere(),
                self.annual(), self.equities(), self.energy(), self.assets()]


def build_pair(raw: bytes, day: str) -> dict[str, list[dict]]:
    pages = dict(pdfium_pages(raw))
    labels = {key: market.COVER[key] for key in REQUIRED} | EXTRA
    quotes = market.cover_quotes(pages.pop(1, ""), day, labels)
    trades = {key: trading(pages, day, key) for key in ("sa", "kw-premier", "adx", "dfm")}
    return {lang: Brief(quotes, trades, lang == "ar").findings() for lang in ("en", "ar")}


def build(raw: bytes, day: str, lang: str = "en") -> list[dict]:
    if lang not in ("en", "ar"):
        raise ValueError("Unknown MENA brief language")
    return build_pair(raw, day)[lang]
