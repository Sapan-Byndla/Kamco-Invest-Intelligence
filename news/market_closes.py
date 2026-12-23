"""Prepare the daily MENA closing strip from registered feeds, Kamco research and verified history."""
import csv
import fcntl
import hashlib
import io
import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from lxml import html
from pypdf import PdfReader

from transport import Client
from report_transport import ReportClient, LibraryUnavailable

INDEX = "https://www.kamcoinvest.com/research/type/455"
STORE = Path(__file__).resolve().parents[1] / "web/data/market-closes.json"


# Match the exact benchmark and the market-specific page heading separately.
BENCHMARKS = tuple(
    (entry["name"], entry["venue"], entry["ar"])
    for entry in json.loads((STORE.parents[1] / "lib/ticker-indices.json").read_text())
)
DATE = r"[A-Za-z]+ \d{1,2}, \d{4}"


REGISTER = STORE.parents[2] / "rebuild/sources.json"
ZONE = ZoneInfo("Asia/Kuwait")
FRIDAY_TRADING = {"DFM General Index", "FTSE ADX General Index"}
# One-off exchange notices, not recurring country-level public holidays.
# Bahrain Bourse, National Day closure (trading resumes Sunday, 20 December):
# https://bahrainbourse.com/en/News%20and%20Events/MarketMessages/pages/MarketMsg2026.aspx
EXCHANGE_HOLIDAYS = {"Bahrain All Share": {"2026-12-16", "2026-12-17"}}
NAMES = {name: ar for name, _, ar in BENCHMARKS}
AMOUNT = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
COVER_VALUE = re.compile(rf"\s+[▲▼►■▬═–-]?\s*({AMOUNT})\s+(\(?-?\d+(?:\.\d+)?%\)?)\s+")


def percent(close, previous):
    pct = ((close / previous - 1) * 100).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    return format(pct if pct else abs(pct), ".2f")


def parse_report(pdf):
    pages = PdfReader(io.BytesIO(pdf)).pages
    cover = pages[0].extract_text(extraction_mode="layout")
    heading = re.search(r"MENA Markets Daily Report\s+(" + DATE + ")", cover)
    if not heading:
        raise ValueError("Unknown daily report cover")
    report_date = datetime.strptime(heading[1], "%B %d, %Y").date().isoformat()
    dates = {}
    for page in pages[1:]:
        try:
            text = " ".join(page.extract_text().split())
        except Exception:
            logging.exception("Cannot read market detail page")
            continue
        for name, venue, _ in BENCHMARKS:
            heading = venue + " Daily Report"
            if heading in text:
                stamp = re.search(DATE, text.partition(heading)[2][:180])
                if stamp:
                    try:
                        session = datetime.strptime(stamp[0], "%B %d, %Y").date().isoformat()
                    except ValueError:
                        continue
                    if session <= report_date:
                        dates.setdefault(name, set()).add(session)
    quotes = []
    for name, venue, ar in BENCHMARKS:
        label = name.removeprefix("Kuwait ")
        pattern = re.compile(r"(?:^|\s)" + (r"Kuwait\s+" if name.startswith("Kuwait ") else "")
                             + re.escape(label) + COVER_VALUE.pattern)
        matches = pattern.findall(cover)
        sessions = dates.get(name, set())
        if len(matches) != 1 or len(sessions) != 1:
            continue
        level, raw = matches[0]
        change = Decimal(raw.strip("()%"))
        if raw.startswith("("):
            change = -abs(change)
        level = float(level.replace(",", ""))
        if level > 0:
            quotes.append(dict(name=name, market=venue, ar=ar, level=level, change=str(change),
                               session=sessions.pop(), changeBasis="reported"))
    return report_date, quotes


def cached_report_quotes(edition):
    """Use the two most recent issue dates, even if Kamco hasn't released today's PDF."""
    folder = STORE.parent / "research"
    database = folder / "reports.sqlite3"
    if not database.is_file():
        return []
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        # An imported PDF and its canonical listing can share an issue date.
        # Preserve the preceding baseline and prefer the listing on a tie.
        issues = db.execute("""
            WITH issues AS (
                SELECT r.day, r.source, r.sha, r.id, s.position,
                       dense_rank() OVER (ORDER BY r.day DESC) AS recency
                FROM reports r JOIN series_issues s ON s.id = r.id
                WHERE s.series = 456 AND r.language = 'en' AND r.day <= ? AND r.sha IS NOT NULL
            )
            SELECT day, source, sha FROM issues WHERE recency <= 2
            ORDER BY day DESC, position, id DESC
        """, (edition,)).fetchall()
    verified = {}
    for day, source, digest in issues:
        if day in verified:
            continue
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            continue
        try:
            raw = (folder / "pdf" / (digest + ".pdf")).read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("PDF fingerprint mismatch")
            cover_date, quotes = parse_report(raw)
            if cover_date != day:
                raise ValueError("MENA cover and listing dates disagree")
        except Exception:
            logging.exception("Cannot use cached MENA report for %s", day)
            continue
        if source.startswith("inbox:"):
            source = "/report-files/" + digest[:24]
        eligible = [dict(q, source=source, provider="Kamco Invest", kind="report")
                    for q in quotes if q["session"] < edition]
        if eligible:
            verified[day] = eligible
    # select_quotes resolves corrections in favour of the last value.
    return [q for day in sorted(verified) for q in verified[day]]


def report_quotes(edition):
    try:
        cached = cached_report_quotes(edition)
    except sqlite3.Error:
        logging.exception("Research cache unavailable")
        cached = []
    if not missing_sessions(cached, edition):
        return cached
    try:
        return cached + publisher_quotes(edition)
    except (OSError, ValueError) as exc:
        logging.warning("Kamco market report unavailable, retaining verified closes: %s", exc)
        return cached
    except Exception:
        logging.exception("Market report unavailable")
        return cached


def publisher_quotes(edition):
    client = ReportClient(timeout=20)
    listing = html.fromstring(client.retrieve(INDEX))
    paths = listing.xpath('//a[@hreflang="en" and contains(normalize-space(.),"MENA Markets Daily Report")]/@href')
    verified = []
    sessions_read = 0
    for path in list(dict.fromkeys(paths))[:10]:
        source = urljoin(INDEX, path)
        try:
            detail = html.fromstring(client.retrieve(source))
            links = [urljoin(source, p) for p in detail.xpath('//a/@href')
                     if '/research/pdf/' in p and p.lower().endswith('.pdf')]
            if not links:
                continue
            report_date, quotes = parse_report(client.retrieve(links[0], limit=8_000_000))
        except LibraryUnavailable:
            raise
        except Exception:
            logging.exception("Cannot read market report at %s", source)
            continue
        if report_date > edition:
            continue
        eligible = [dict(q, source=source, provider="Kamco Invest", kind="report")
                    for q in quotes if q["session"] < edition]
        if eligible:
            # Read the preceding issue too. This supplies a baseline on first install
            # and preserves dated markets omitted from the latest issue.
            verified = eligible + verified
            sessions_read += 1
            if sessions_read == 2:
                break
    return verified


def online_quotes(feed, edition):
    """A registered public CSV must explicitly identify each session and its previous closing level."""
    url = feed["url"]
    if not feed.get("licenseUrl") or not feed.get("publisher") or urlsplit(url).scheme != "https":
        raise ValueError("Incomplete public daily close feed registration")
    raw = Client({urlsplit(url).netloc}, timeout=15).retrieve(url)
    fields = feed["columns"]
    rows = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if not set(fields.values()).issubset(rows.fieldnames or []):
        raise ValueError("Closing feed schema changed")
    result = {}
    for row in rows:
        name = feed["benchmarks"].get(row[fields["symbol"]])
        if name not in NAMES:
            continue
        try:
            day = date.fromisoformat(row[fields["session"]]).isoformat()
            level, prev = (Decimal(row[fields[k]].replace(",", "")) for k in ("close", "previousClose"))
            if day >= edition or not all(v.is_finite() and v > 0 for v in (level, prev)):
                continue
            change = percent(level, prev)
        except (ValueError, InvalidOperation, TypeError, AttributeError):
            continue
        quote = dict(name=name, ar=NAMES[name], session=day, level=float(level), change=change,
                     previousClose=float(prev), source=url, provider=feed["publisher"], kind="online",
                     licenseUrl=feed["licenseUrl"], changeBasis="previousClose")
        key = (name, day)
        if key not in result:
            result[key] = quote
        elif result[key] != quote:
            result[key] = None  # Conflicting duplicate session.
    return [q for q in result.values() if q]


def previous_weekday(name, session, *, skip_holidays=True):
    day = date.fromisoformat(session) - timedelta(days=1)
    weekend = (5, 6) if name in FRIDAY_TRADING else (4, 5)
    holidays = EXCHANGE_HOLIDAYS.get(name, ()) if skip_holidays else ()
    while day.weekday() in weekend or day.isoformat() in holidays:
        day -= timedelta(days=1)
    return day.isoformat()


def eligible_quote(q, edition):
    return (q["name"] in NAMES and q["session"] < edition
            and q["session"] not in EXCHANGE_HOLIDAYS.get(q["name"], ()))


def session_status(q, edition):
    """Recompute edition-specific flags even when reusing a previous quote."""
    name = q["name"]
    expected = previous_weekday(name, edition)
    row = dict(q, carried=q["session"] < expected)
    row.pop("holiday", None)
    if q["session"] == expected and expected != previous_weekday(name, edition, skip_holidays=False):
        row["holiday"] = True
    return row


def missing_sessions(quotes, edition):
    current = {q["name"] for q in quotes if eligible_quote(q, edition)
               and previous_weekday(q["name"], edition) <= q["session"]}
    return len(current) != len(BENCHMARKS)


def select_quotes(history, fresh, edition):
    prior = {}
    known = {}
    for day, snapshot in sorted(history.items()):
        if day > edition or snapshot.get("version") not in (2, 3):
            continue
        for quote in snapshot["quotes"]:
            if eligible_quote(quote, edition):
                row = {**quote, "source": quote.get("source") or snapshot["source"]}
                known[row["name"], row["session"]] = row
                old = prior.get(row["name"])
                if not old or old["session"] <= row["session"]:
                    prior[row["name"]] = row
    fresh = [q for q in fresh if eligible_quote(q, edition)]
    for row in fresh:
        key = (row["name"], row["session"])
        if key not in known or known[key].get("kind") != "online" or row.get("kind") == "online":
            known[key] = row
    selected = []
    for name, _, _ in BENCHMARKS:
        old = prior.get(name)
        candidates = [q for q in fresh if q["name"] == name]
        if old:
            candidates.insert(0, old)
        if not candidates:
            continue
        # Newer session first; direct feed wins same-session ties. Fresh corrections
        # from the same source take priority over a previously staged value.
        q = max(enumerate(candidates), key=lambda v: (v[1]["session"], v[1].get("kind") == "online", v[0]))[1]
        row = session_status(q, edition)
        row.setdefault("kind", "report")
        row.setdefault("provider", "Kamco Invest")
        if row["kind"] == "report" and row.get("changeBasis") != "previousClose":
            # Only compare adjacent sessions on this exchange's calendar.
            prevday = previous_weekday(name, row["session"])
            previous = known.get((name, prevday))
            if previous:
                prev = Decimal(str(previous["level"]))
                if prev > 0:
                    measured = percent(Decimal(str(row["level"])), prev)
                    reported = Decimal(row["change"])
                    # Check the calculated return against the published rounded DTD.
                    tolerance = Decimal(1).scaleb(reported.as_tuple().exponent) / 2 + Decimal(".005")
                    if abs(Decimal(measured) - reported) <= tolerance:
                        row.update(change=measured, previousClose=float(prev), previousSession=prevday,
                                   changeBasis="previousClose")
        selected.append(row)
    return selected


def save_history(history):
    with NamedTemporaryFile(mode="w", dir=STORE.parent, delete=False) as f:
        json.dump(dict(sorted(history.items())[-14:]), f, ensure_ascii=False)
    Path(f.name).replace(STORE)


def refresh(edition_date, *, force=False, cache_only=False):
    """An incoming PDF can trigger a local refresh independent of the network retry timer."""
    STORE.parent.mkdir(parents=True, exist_ok=True)
    with (STORE.parent / ".market-closes.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        history = json.loads(STORE.read_text()) if STORE.exists() else {}
        last = history.get(edition_date, {})
        now = datetime.now(ZONE)
        if last.get("version") == 3 and not force and not cache_only:
            # A previous worker cleared retryUntil at 07:00 even for stale snapshots.
            # Decide from the actual trading dates so those editions recover on restart.
            if edition_date != now.date().isoformat():
                return
            if not missing_sessions(last["quotes"], edition_date):
                # A newly verified closure can resolve a stale snapshot without
                # fetching anything. Keep the original check and session dates.
                quotes = select_quotes(history, [], edition_date)
                if quotes != last["quotes"] or last.get("retryUntil"):
                    last.update(quotes=quotes, retryUntil=None)
                    save_history(history)
                return
            checked = datetime.fromisoformat(last["checkedAt"])
            interval = timedelta(minutes=10) if checked.hour < 12 else timedelta(hours=1)
            if now < checked + interval:
                return
        config = json.loads(REGISTER.read_text())["news_edition"]["market_closes"]
        if not config["enabled"]:
            return
        if cache_only:
            fresh = cached_report_quotes(edition_date)
            if not fresh:
                return
        else:
            fresh = []
            for feed in config["public_daily_feeds"]:
                try:
                    fresh.extend(online_quotes(feed, edition_date))
                except Exception:
                    logging.exception("End-of-day feed unavailable: %s", feed.get("publisher", "unidentified source"))
            fresh.extend(report_quotes(edition_date))
        quotes = select_quotes(history, fresh, edition_date)
        if not quotes:
            raise ValueError("No verified closing levels available")
        release = datetime.fromisoformat(edition_date).replace(tzinfo=ZONE, hour=7)
        partial = missing_sessions(quotes, edition_date)
        end = release.replace(hour=0) + timedelta(days=1)
        # Importing a partial PDF should not postpone an already due web retry.
        checked = last.get("checkedAt", now.isoformat()) if cache_only else now.isoformat()
        history[edition_date] = dict(version=3, date=edition_date, source=INDEX, quotes=quotes,
                                     checkedAt=checked, availableAt=release.isoformat(),
                                     retryUntil=end.isoformat() if partial and now < end else None)
        save_history(history)
        return quotes


def schedule():
    while True:
        now = datetime.now(ZONE)
        start = now.replace(hour=6, minute=0, second=0, microsecond=0)
        if now >= start:
            try:
                refresh(now.date().isoformat())
            except Exception:
                logging.exception("Daily close refresh failed")
            start += timedelta(days=1)
        time.sleep(min(600, max(1, (start - datetime.now(ZONE)).total_seconds())))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Refresh only the daily closing strip")
    parser.add_argument("--edition-date", default=datetime.now(ZONE).date().isoformat(), type=date.fromisoformat)
    args = parser.parse_args()
    if args.edition_date > datetime.now(ZONE).date():
        parser.error("Future edition date")
    for q in refresh(args.edition_date.isoformat(), force=True) or []:
        print(q["name"], q["session"], q["level"], q["change"], "carried" if q["carried"] else q["provider"])
