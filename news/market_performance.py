"""Read returns and turnover exclusively from one verified Kamco MENA daily PDF."""
import hashlib
import json
import logging
import re
from datetime import date, datetime
from decimal import Decimal
from typing import NamedTuple

from market_closes import AMOUNT, DATE
from report_summary import pdfium_pages

SERIES_ID = 456
VERSION = 2  # Only PDF-native amounts and units. Never reuse converted snapshots.
# Stable keys and unambiguous labels on the English MENA report cover, in display order.
COVER = {
    "kw-premier": "Kuwait Premier Market Index",
    "kw-main50": "Kuwait Main 50 Index",
    "kw-main": "Kuwait Main Market Index",
    "kw-all": "Kuwait All Share Index",
    "sa": "Saudi Arabia TADAWUL All Share Index",
    "dfm": "UAE - Dubai DFM General Index",
    "nasdaq-dubai": "UAE - Nasdaq Dubai FTSE NASDAQ Dubai UAE 20 Index",
    "adx": "UAE - Abu Dhabi FTSE ADX General Index",
    "qa": "Qatar QE 20 Index",
    "bh": "Bahrain Bahrain All Share",
    "om": "Oman MSX 30 Index",
    "eg": "Egypt EGX 30",
    "jo": "Jordan ASE Index",
    "tn": "Tunisia Tunisia Index",
    "ma": "Morocco MASI",
    "us": "U.S.A S&P 500",
    "gb": "UK FTSE 100",
    "cn": "China SSE Composite Index",
    "jp": "Japan NIKKEI 225",
    "in": "India SENSEX",
    "brent": "Oil Brent",
    "gold": "Gold Gold Spot $/Oz",
    "silver": "Silver Silver Spot $/Oz",
    "bitcoin": "Bitcoin Bitcoin USD Cross",
    "kwd-usd": "KWD/USD Kuwaiti Dinar / USD Cross",
}
# The four Kuwait indices share a single market-wide value, shown only once.
# Match by heading, not page number. An exchange's page can be omitted on a holiday.
VENUES = {
    "kw-premier": ("Boursa Kuwait", "KWD"),
    "sa": ("Saudi Tadawul", "SAR"),
    "dfm": ("Dubai Financial Market", "AED"),
    "nasdaq-dubai": ("Nasdaq Dubai", "USD"),
    "adx": ("Abu Dhabi Securities Exchange", "AED"),
    "qa": ("Qatar Exchange", "QAR"),
    "bh": ("Bahrain Bourse", "BHD"),
    "om": ("Muscat Stock Exchange", "OMR"),
    "eg": ("The Egyptian Exchange", "EGP"),
    "jo": ("Amman Stock Exchange", "JOD"),
    "tn": ("Tunisia Stock Exchange", "TND"),
    "ma": ("Casablanca Stock Exchange", "MAD"),
}
PCT = rf"(?:\({AMOUNT}%\)|-?{AMOUNT}%)"
FIGURE = rf"(?:\({AMOUNT}\)|-?{AMOUNT})"
TURNOVER = re.compile(rf"Value Traded\s*\(([^)]+)\)\s+({AMOUNT})\s+{FIGURE}\s+({PCT})\s+({AMOUNT})\s+{AMOUNT}\s*$")


class Quote(NamedTuple):
    level: Decimal
    dtd: Decimal
    ytd: Decimal


def decimal_field(text):
    value = Decimal(text.strip("()%").replace(",", ""))
    # Keep the report's precision and the sign of a rounded (0.0%).
    return value.copy_negate() if text.startswith("(") else value


def cover_quotes(cover, day, labels):
    """Validate the common cover and extract only the benchmarks needed by the caller."""
    lines = [" ".join(line.split()) for line in cover.splitlines()]
    dates = re.findall(DATE, cover)
    if ("MENA Markets Daily Report" not in cover or len(dates) != 1
            or datetime.strptime(dates[0], "%B %d, %Y").date().isoformat() != day):
        raise ValueError("MENA report cover and issue dates disagree")
    if not re.search(rf"DTD\s+Change\s+YTD\s*%\s+{day[:4]}\b", cover):
        raise ValueError("Unrecognized DTD/YTD columns")
    rows = {}
    for key, label in labels.items():
        pattern = re.compile(rf"(?:^| ){re.escape(label)} +[▲▼►■▬═–=-]?\s*({AMOUNT}) +({PCT}) +({PCT})(?: +{PCT})?$", re.I)
        matches = [match for line in lines if (match := pattern.search(line))]
        if len(matches) != 1 or decimal_field(matches[0][1]) <= 0:
            raise ValueError(f"Missing or ambiguous performance row for {key}")
        rows[key] = Quote(*map(decimal_field, matches[0].groups()))
    return rows


def cover_rows(cover, day):
    return [dict(key=key, dtd=str(row.dtd), ytd=str(row.ytd))
            for key, row in cover_quotes(cover, day, COVER).items()]


def trading_details(text, venue, currency, day):
    tail = " ".join(text.split()).partition(venue + " Daily Report")[2]
    stamp = re.search(DATE, tail[:180])
    if not stamp:
        raise ValueError("No session date")
    session = datetime.strptime(stamp[0], "%B %d, %Y").date()
    if session > date.fromisoformat(day):
        raise ValueError("Future trading session")
    entries = [match for line in text.splitlines() if (match := TURNOVER.search(" ".join(line.split())))]
    if len(entries) != 1:
        raise ValueError("Missing or ambiguous trading indicators")
    unit, value, change, avg = entries[0].groups()
    unit = unit.replace("’", "'")
    codes = {"JD": "JOD", "DT": "TND"}
    parts = unit.split()
    if len(parts) != 2 or sum(part in ("Mn", "'000") for part in parts) != 1:
        raise ValueError("Unknown trading unit")
    code = next(c for c in parts if c not in ("Mn", "'000"))
    if codes.get(code, code) != currency:
        raise ValueError("Currency mismatch")
    year = int(day[:4])
    header = rf"YTD[- ](?:{year}|{year % 100:02})\s+YTD[- ](?:{year-1}|{(year-1) % 100:02})\b"
    if not re.search(header, " ".join(text.split()).partition("Value Traded (")[0][-440:]):
        raise ValueError("Unrecognized YTD average columns")
    # Keep the exact printed scale, thousands separators and decimal precision.
    return dict(session=session.isoformat(), unit=unit, traded=value, averageTraded=avg), decimal_field(change)


def turnover(text, venue, currency, day):
    return trading_details(text, venue, currency, day)[0]


def venue_page(pages, venue):
    details = [(number, text) for number, text in pages.items()
               if venue + " Daily Report" in " ".join(text.split())]
    if len(details) != 1:
        raise ValueError("No unique venue page")
    return details[0]


def parse_performance(raw, day):
    pages = dict(pdfium_pages(raw))
    rows = cover_rows(pages.pop(1), day)
    for row in rows:
        if row["key"] not in VENUES:
            continue
        venue, currency = VENUES[row["key"]]
        try:
            number, text = venue_page(pages, venue)
            row.update(turnover(text, venue, currency, day), page=number)
        except ValueError as exc:
            logging.warning("Omitting %s turnover on %s: %s", venue, day, exc)
    return rows


def stage(db, issue, path):
    """Only a verified PDF can populate or replace its performance table."""
    current = db.execute("""SELECT 1 FROM market_performance
                            WHERE report_id=? AND day=? AND sha=? AND version=?""",
                         (issue["id"], issue["day"], issue["sha"], VERSION)).fetchone()
    if current:
        return
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != issue["sha"]:
        raise ValueError("Performance report fingerprint mismatch")
    rows = parse_performance(raw, issue["day"])
    with db:
        # The original SQLite schema requires a non-null retry column.
        db.execute("""INSERT OR REPLACE INTO market_performance(report_id,day,sha,version,payload,retry)
                      VALUES(?,?,?,?,?,0)""", (issue["id"], issue["day"], issue["sha"], VERSION, json.dumps(rows)))
    return rows
