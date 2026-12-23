"""Kamco report discovery, original PDFs and local, page-cited AI briefs."""
import argparse
import fcntl
import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import tempfile
import time
from contextlib import ExitStack, closing
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit
from zoneinfo import ZoneInfo

from lxml import html
from pypdf import PdfReader

from local_model import MODEL, model_session, server_binary
from report_summary import summarize
import market_closes
import market_performance
import report_inbox
from sources import ROOT
from report_transport import ReportClient as Client, HOSTS, LibraryUnavailable, approved
from transport import RobotsUnavailable

BASE = "https://www.kamcoinvest.com"
INDEX = BASE + "/research/type/all"
ZONE = ZoneInfo("Asia/Kuwait")
DATA = ROOT / "web/data/research"
BRIEF_VERSION = 2
DAILY_BRIEF_VERSION = 3  # Two languages, keyed by the English issue's fingerprint.
DAILY_SERIES = (456, 457)
CATALOG = json.loads((ROOT / "web/lib/report-series.json").read_text())
SERIES = [entry["id"] for group in CATALOG for entry in group["series"]]
DAILIES = {entry["id"]: entry["en"].casefold() for entry in CATALOG[0]["series"]}
FILTERED = BASE + "/research/archives?term_node_tid_depth_1="


def connect():
    DATA.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATA / "reports.sqlite3", timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS reports (
          id TEXT PRIMARY KEY, source TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
          day TEXT NOT NULL, language TEXT NOT NULL, available TEXT NOT NULL,
          pdf TEXT, sha TEXT, pages INTEGER, wanted INTEGER DEFAULT 0,
          checked TEXT, retry REAL DEFAULT 0, error TEXT);
        CREATE INDEX IF NOT EXISTS reports_day ON reports(day DESC,id DESC);
        CREATE TABLE IF NOT EXISTS briefs (
          sha TEXT, version INTEGER, language TEXT, findings TEXT NOT NULL,
          PRIMARY KEY(sha,version,language));
        CREATE TABLE IF NOT EXISTS series_issues (
          series INTEGER NOT NULL, id TEXT NOT NULL, visible TEXT NOT NULL, position INTEGER NOT NULL,
          PRIMARY KEY(series,id));
        CREATE TABLE IF NOT EXISTS series_checks (
          series INTEGER PRIMARY KEY, checked TEXT, retry REAL DEFAULT 0, empty INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS market_performance (
          report_id TEXT PRIMARY KEY, day TEXT NOT NULL, sha TEXT NOT NULL,
          version INTEGER NOT NULL, payload TEXT NOT NULL, retry REAL NOT NULL);
    """)
    return db


def parse_listing(raw):
    doc = html.fromstring(raw)
    rows = []
    for box in doc.xpath('//div[contains(concat(" ",normalize-space(@class)," ")," views-row ")]'):
        anchors = box.xpath('.//*[contains(concat(" ",normalize-space(@class)," ")," views-field-title ")]//a[@href]')
        if not anchors:
            continue
        a = anchors[0]
        url = urljoin(BASE, a.get("href"))
        title = " ".join(a.text_content().split())
        stamp = box.xpath("string(.//time/@datetime)")[:10]
        date.fromisoformat(stamp)
        if not title or not approved(url):
            raise ValueError("Unrecognised research listing")
        identifier = re.fullmatch(r"/(?:ar/)?node/(\d+)", urlsplit(url).path)
        key = identifier[1] if identifier else hashlib.sha256(url.encode()).hexdigest()[:24]
        arabic = re.search(r"(?:[-_( ]ar(?:abic)?[)_ ]*$)|[\u0600-\u06ff]", title, re.I)
        rows.append((key, url, title, stamp, "ar" if arabic or a.get("hreflang") == "ar" else "en"))
    if not rows and not any("no results found" in el.text_content().lower()
                            for el in doc.xpath('//*[contains(@class,"view-empty")]')):
        raise ValueError("No dated Kamco report entries found")
    return rows


def edition_name(title):
    return re.sub(r"[ _(-]+(?:en|eng|english|ar|arabic)[ )_-]*$", "", title.strip(), flags=re.I).casefold()


def collect_series(db, client, series, now, latest=()):
    # The date in Latest Reports can advance before the series archive is tagged.
    # Only exact daily titles can independently identify their series.
    daily = [r for r in latest if edition_name(r[2]) == DAILIES.get(series)]
    try:
        rows = parse_listing(client.retrieve(FILTERED + str(series)))
    except Exception:
        if not daily:
            raise
        rows = []
        logging.info("Using dated Latest Reports entries for daily series %s", series)
    rows = [r for r in rows + daily if r[3] <= now.date().isoformat()]
    release = now.replace(hour=7, minute=0, second=0, microsecond=0)
    selected = {}
    if rows:
        day = max(row[3] for row in rows)
        for row in rows:
            if row[3] == day:
                selected.setdefault(row[4], row)
        # Occasionally an edition is on Latest Reports before it is tagged in the archive.
        names = {edition_name(row[2]) for row in selected.values()}
        for row in latest:
            if row[3] == day and edition_name(row[2]) in names:
                selected.setdefault(row[4], row)
    with db:
        for pos, (key, url, title, day, language) in enumerate(selected.values()):
            visible = max(release, datetime.fromisoformat(day).replace(tzinfo=ZONE,hour=7)).isoformat()
            # Both languages of a daily summary belong to the English PDF.
            daily_pair = series in DAILY_SERIES
            expected = (2 if language == "en" else 0) if daily_pair else 1
            db.execute("""INSERT INTO reports(id,source,title,day,language,available,wanted)
                          VALUES(?,?,?,?,?,?,1) ON CONFLICT(id) DO UPDATE SET
                          title=excluded.title, day=excluded.day, language=excluded.language,
                          wanted=CASE WHEN reports.sha IS NULL OR
                            (SELECT count(*) FROM briefs WHERE sha=reports.sha AND version=?
                              AND (language=excluded.language OR (? AND language IN ('en','ar')))) < ?
                            THEN max(reports.wanted,1) ELSE reports.wanted END""",
                       (key,url,title,day,language,visible,
                        DAILY_BRIEF_VERSION if daily_pair else BRIEF_VERSION, daily_pair, expected))
            db.execute("""INSERT INTO series_issues VALUES(?,?,?,?) ON CONFLICT(series,id)
                          DO UPDATE SET position=excluded.position""",(series,key,visible,pos))
        retry = 0
        if series in DAILIES and not all(
            lang in selected and selected[lang][3] == now.date().isoformat() for lang in ("en", "ar")
        ):
            # Both daily series can arrive after the first morning poll.
            retry = now.timestamp() + (600 if now.hour < 12 else 3600)
        db.execute("INSERT OR REPLACE INTO series_checks VALUES(?,?,?,?)",
                   (series,now.date().isoformat(),retry,int(not rows)))


def pdf_link(raw, source):
    doc = html.fromstring(raw)
    for href in doc.xpath('//*[contains(@class,"field--name-field-research-document")]//a/@href'
                          ' | //a[contains(@href,"/research/pdf/")]/@href'):
        url = urljoin(source, href)
        parts = urlsplit(url)
        path = unquote(parts.path)
        if approved(url) and path.startswith("/sites/default/files/") and path.lower().endswith(".pdf"):
            return parts._replace(path=quote(path, safe="/-._~()")).geturl()
    raise ValueError("Kamco has not supplied an accessible PDF link")


def local_pdf(sha):
    return DATA / "pdf" / (sha + ".pdf")


def save_pdf(raw, digest):
    dest = local_pdf(digest)
    dest.parent.mkdir(exist_ok=True)
    if not dest.exists() or hashlib.sha256(dest.read_bytes()).hexdigest() != digest:
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
            f.write(raw)
        os.replace(f.name, dest)
    dest.touch()


def trim_cache(db):
    # Bibliographic records and AI briefs are permanent; originals can be restored from Kamco.
    files = sorted((DATA/"pdf").glob("*.pdf"), key=lambda f:f.stat().st_mtime)
    size = sum(f.stat().st_size for f in files)
    # Preserve local-only documents and the latest verified issue of each language.
    pinned = {r[0] for r in db.execute("""
        SELECT sha FROM reports WHERE source LIKE 'inbox:%'
        UNION SELECT sha FROM (
            SELECT r.sha, row_number() OVER (
                PARTITION BY s.series, r.language ORDER BY r.day DESC,s.position,r.id DESC
            ) AS preference FROM reports r JOIN series_issues s ON s.id=r.id
            WHERE r.sha IS NOT NULL
        ) WHERE preference=1""")}
    for f in files:
        if size <= 256 * 1024**2:
            break
        if f.stem in pinned:
            continue
        size -= f.stat().st_size
        f.unlink(missing_ok=True)


def fetch_document(db, client, row, now):
    url = pdf_link(client.retrieve(row["source"]), row["source"])
    if not row["sha"]:
        with db:
            db.execute("UPDATE reports SET pdf=? WHERE id=?", (url,row["id"]))
    raw = client.retrieve(url, limit=48_000_000)
    if not raw.startswith(b"%PDF-"):
        raise ValueError("Publisher returned a non-PDF document")
    reader = PdfReader(io.BytesIO(raw))
    pages = len(reader.pages)
    if pages < 1:
        raise ValueError("Empty report")
    digest = hashlib.sha256(raw).hexdigest()
    # A publisher may roll the listing forward before replacing the PDF.
    # Don't let a prior day's fingerprint serve its cached brief on a new card.
    if db.execute("""SELECT 1 FROM series_issues s JOIN reports old ON old.sha=?
                     WHERE s.id=? AND s.series IN (456,457) AND old.day<>?""",
                  (digest, row["id"], row["day"])).fetchone():
        raise ValueError("Waiting for the new daily PDF. The file belongs to a different issue date.")
    save_pdf(raw, digest)
    with db:
        db.execute("UPDATE reports SET pdf=?,sha=?,pages=?,checked=?,error=NULL WHERE id=?",
                   (url,digest,pages,now.date().isoformat(),row["id"]))
    return digest, reader


def document(db, client, key, now, recheck=False):
    # Same lock for the interactive reader and morning worker. It is released
    # before AI generation so opening the PDF never waits for inference.
    with (DATA/".pdf.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        row = db.execute("SELECT * FROM reports WHERE id=?", (key,)).fetchone()
        if not row:
            raise ValueError("Unknown Kamco report")
        digest = row["sha"]
        local = row["source"].startswith("inbox:")
        if digest and local_pdf(digest).exists():
            if hashlib.sha256(local_pdf(digest).read_bytes()).hexdigest() == digest:
                # A failed website recheck must not prevent a cached brief from completing.
                if local or not recheck or client.unavailable or row["checked"] == now.date().isoformat():
                    local_pdf(digest).touch()
                    return digest, None
        if local:
            raise ValueError("Restore the original document to the Kamco report inbox")
        return fetch_document(db,client,row,now)


def daily_findings(series, raw, day, pages):
    """Build a complete pair before committing either language."""
    if series == 456:
        from mena_daily import build_pair
    elif series == 457:
        from kuwait_daily import build_pair
    else:
        raise ValueError("Unrecognised daily report series")
    pair = build_pair(raw, day)
    for lang in ("en", "ar"):
        findings = pair[lang]
        if len(findings) != 8:
            raise ValueError("Expected eight market findings")
        for item in findings:
            refs = item["pages"]
            if (not refs or item["page"] != refs[0] or
                    any(type(n) is not int or not 1 <= n <= pages for n in refs) or
                    not item["text"].strip() or not item["text"].startswith(item.get("lead", ""))):
                raise ValueError("Invalid daily finding or page reference")
    if [f["pages"] for f in pair["en"]] != [f["pages"] for f in pair["ar"]]:
        raise ValueError("Inconsistent daily page references")
    return pair


def save_daily(db, row, digest, pages, *, rebuild=False):
    # The English original has the full set of tables. The reader matches it
    # by series and day, even if the Arabic edition arrives first or late.
    if row["language"] != "en":
        return
    if not rebuild and db.execute("""SELECT count(*) FROM briefs WHERE sha=? AND version=?
                                     AND language IN ('en','ar')""",
                                  (digest, DAILY_BRIEF_VERSION)).fetchone()[0] == 2:
        return
    raw = local_pdf(digest).read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Daily summary: PDF fingerprint mismatch")
    try:
        pair = daily_findings(row["series"], raw, row["day"], pages)
    except Exception as exc:
        raise ValueError(f"Daily summary: {exc}") from exc
    with db:
        db.executemany("INSERT OR REPLACE INTO briefs VALUES(?,?,?,?)",
                       [(digest, DAILY_BRIEF_VERSION, lang, json.dumps(pair[lang], ensure_ascii=False))
                        for lang in ("en", "ar")])


def prepare(db, client, row, now, get_model):
    is_daily = row["series"] in DAILY_SERIES
    digest, reader = document(db,client,row["id"],now,recheck=not is_daily or bool(row["error"]))
    if is_daily:
        save_daily(db, row, digest, len(reader.pages) if reader else row["pages"])
    elif not db.execute("SELECT 1 FROM briefs WHERE sha=? AND version=? AND language=?",
                      (digest,BRIEF_VERSION,row["language"])).fetchone():
        if reader is None:
            reader = PdfReader(io.BytesIO(local_pdf(digest).read_bytes()))
        def request(endpoint, payload):
            return get_model()(endpoint, payload, timeout=150)
        findings = summarize(reader,row["title"],row["language"],request,path=local_pdf(digest))
        with db:
            db.execute("INSERT OR REPLACE INTO briefs VALUES(?,?,?,?)",
                       (digest,BRIEF_VERSION,row["language"],json.dumps(findings,ensure_ascii=False)))
    with db:
        db.execute("UPDATE reports SET wanted=0,error=NULL,retry=0 WHERE id=?", (row["id"],))


def prepare_performance(db, client, now):
    primary = db.execute("""SELECT r.* FROM reports r JOIN series_issues s ON s.id=r.id
                            WHERE s.series=? AND r.language='en' AND r.day<=?
                            ORDER BY r.day DESC,(r.sha IS NULL),s.position,r.id DESC LIMIT 1""",
                         (market_performance.SERIES_ID, now.date().isoformat())).fetchone()
    if not primary:
        return
    if not primary["sha"] or not local_pdf(primary["sha"]).is_file():
        if client.unavailable or primary["retry"] > now.timestamp():
            return
        try:
            document(db, client, primary["id"], now)
        except Exception as exc:
            with db:
                db.execute("UPDATE reports SET error=?,retry=? WHERE id=?",
                           (str(exc)[:180],now.timestamp()+900,primary["id"]))
            raise
        primary = db.execute("SELECT * FROM reports WHERE id=?", (primary["id"],)).fetchone()
    return market_performance.stage(db, primary, local_pdf(primary["sha"]))


def work(db, client, now):
    with ExitStack() as stack:
        request = None
        def get_model():
            nonlocal request
            if request is None:
                request = stack.enter_context(model_session(server_binary(),MODEL))
            return request
        for row in db.execute("""SELECT r.*, s.series FROM reports r LEFT JOIN series_issues s
                                ON s.id=r.id AND s.series IN (456,457)
                                WHERE wanted>0 AND retry<=?
                                ORDER BY wanted DESC, (s.series IS NOT NULL) DESC, day DESC, r.id DESC""",
                              (time.time(),)).fetchall():
            if client.offline and (not row["sha"] or not local_pdf(row["sha"]).is_file()):
                continue
            try:
                prepare(db,client,row,now,get_model)
            except Exception as exc:
                logging.warning("Report %s pending: %s", row["id"], exc)
                with db:
                    db.execute("UPDATE reports SET error=?,retry=? WHERE id=?",
                               (str(exc)[:180],time.time()+900,row["id"]))
    with (DATA/".pdf.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        trim_cache(db)


def discover(db, client, now, force):
    day = now.date().isoformat()
    checks = {r["series"]: r for r in db.execute("SELECT * FROM series_checks")}
    due = [key for key in SERIES if force or key not in checks or
           ((checks[key]["checked"] != day or checks[key]["retry"])
            and checks[key]["retry"] <= now.timestamp())]
    if not due:
        return
    latest = []
    blocked = None
    try:
        latest = parse_listing(client.retrieve(INDEX))
    except (RobotsUnavailable, LibraryUnavailable) as exc:
        blocked = exc
    except Exception as exc:
        logging.warning("Latest Reports index unavailable: %s", exc)
    pending = []
    for key in due:
        if blocked:
            pending.append(key)
            continue
        try:
            collect_series(db, client, key, now, latest)
        except (RobotsUnavailable, LibraryUnavailable) as exc:
            blocked = exc
            pending.append(key)
        except Exception as exc:
            logging.warning("Report series %s pending: %s", key, exc)
            pending.append(key)
    if blocked:
        logging.warning("Kamco library unavailable for %d series: %s. Retrying later.", len(pending), blocked)
    if pending:
        delay = 900 if now.hour < 12 else 3600
        with db:
            db.executemany("""INSERT INTO series_checks(series,retry) VALUES(?,?)
                              ON CONFLICT(series) DO UPDATE SET retry=excluded.retry""",
                           [(key, now.timestamp()+delay) for key in pending])


def stage_markets(db, client, now):
    rows = prepare_performance(db, client, now)
    if rows:
        try:
            market_closes.refresh(now.date().isoformat(), cache_only=True)
        except Exception:
            logging.exception("Ticker will retry independently of the verified performance table")
    return rows


def rebuild_dailies(db):
    """Local-only rebuild. Don't touch unrelated briefs, PDFs or scheduled jobs."""
    done = 0
    failed = []
    for row in db.execute("""SELECT r.*,s.series FROM reports r JOIN series_issues s ON s.id=r.id
                             WHERE s.series IN (456,457) AND language='en' AND sha IS NOT NULL
                             ORDER BY day DESC""").fetchall():
        if not local_pdf(row["sha"]).is_file():
            continue
        try:
            save_daily(db, row, row["sha"], row["pages"], rebuild=True)
        except Exception as exc:
            logging.warning("Report %s pending: %s", row["id"], exc)
            failed.append(row["id"])
            continue
        with db:
            db.execute("UPDATE reports SET wanted=0,error=NULL,retry=0 WHERE id=?", (row["id"],))
        done += 1
    print(f"Prepared {done} daily issues in English and Arabic")
    if failed:
        raise RuntimeError("Daily issues need review: " + ", ".join(failed))


def run(*, force=False, performance_only=False, inbox_only=False, daily_briefs_only=False):
    with closing(connect()) as db, (DATA/".worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            if daily_briefs_only:
                raise RuntimeError("Report worker is busy, retry after the current run")
            return
        if daily_briefs_only:
            return rebuild_dailies(db)
        now = datetime.now(ZONE)
        client = Client(HOSTS, timeout=35, offline=inbox_only)
        if performance_only:
            rows = stage_markets(db, client, now)
            print(f"Published {len(rows)} performance rows" if rows else "No new performance table to stage")
            return
        # Refresh previously generated narrative briefs for the formats with dedicated table readers.
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS brief_upgrades (name TEXT PRIMARY KEY)")
            if db.execute("INSERT OR IGNORE INTO brief_upgrades VALUES (?)",
                          (f"daily-markets-v{DAILY_BRIEF_VERSION}",)).rowcount:
                db.execute("""UPDATE reports SET wanted=max(wanted,1),retry=0
                              WHERE language='en' AND sha IS NOT NULL
                              AND id IN (SELECT id FROM series_issues WHERE series IN (456,457))
                              AND (SELECT count(*) FROM briefs WHERE sha=reports.sha
                                   AND version=? AND language IN ('en','ar')) < 2""",
                           (DAILY_BRIEF_VERSION,))
            if db.execute("INSERT OR IGNORE INTO brief_upgrades VALUES ('monthly-and-earnings-tables-v1')").rowcount:
                affected = """SELECT id FROM reports WHERE lower(title) LIKE '%monthly databank%'
                    OR lower(title) LIKE '%fixed income monthly chartbook%'
                    OR (lower(title) LIKE '%kuwait quarterly earnings%' AND language='ar')"""
                db.execute(f"DELETE FROM briefs WHERE sha IN (SELECT sha FROM reports WHERE id IN ({affected}))")
                db.execute(f"UPDATE reports SET wanted=1,retry=0 WHERE id IN ({affected})")
            if db.execute("INSERT OR IGNORE INTO brief_upgrades VALUES ('legacy-sector-fonts-v1')").rowcount:
                affected = """SELECT r.id FROM reports r JOIN series_issues s ON s.id=r.id
                              WHERE (s.series=465 AND r.language='ar') OR s.series=469"""
                db.execute(f"DELETE FROM briefs WHERE sha IN (SELECT sha FROM reports WHERE id IN ({affected}))")
                db.execute(f"UPDATE reports SET wanted=1,retry=0 WHERE id IN ({affected})")
        if now.hour >= 6 or inbox_only:
            imported = report_inbox.ingest(db, DATA, now)
            if imported or inbox_only:
                print(f"Registered {imported} new Kamco PDFs from the report inbox")
            if not inbox_only:
                discover(db, client, now, force)
                if force and not client.unavailable:
                    # A manual retry after a network switch should not wait for backoff.
                    with db:
                        db.execute("UPDATE reports SET retry=0 WHERE wanted>0 AND sha IS NULL")
            # Stage numeric data before the optional, slower AI summary step.
            try:
                rows = stage_markets(db, client, now)
                if rows:
                    print(f"Staged {len(rows)} verified performance rows")
            except Exception:
                logging.exception("Keeping the previous verified market performance table")
        work(db,client,now)


def schedule():
    while True:
        try:
            run()
        except Exception:
            logging.exception("Research report collection failed")
        now = datetime.now(ZONE)
        next_start = now.replace(hour=6,minute=0,second=0,microsecond=0)
        if next_start <= now:
            next_start += timedelta(days=1)
        time.sleep(min(60,max(1,(next_start-now).total_seconds())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--document",help="Restore a known PDF and queue its brief")
    parser.add_argument("--inbox-only", action="store_true",
                        help="Process approved local research PDFs without polling the online catalogue")
    parser.add_argument("--performance-only", action="store_true",
                        help="Stage the latest registered English MENA performance table without running AI summaries")
    parser.add_argument("--daily-briefs-only", action="store_true",
                        help="Rebuild bilingual Kuwait and MENA summaries from cached English PDFs only")
    args = parser.parse_args()
    if args.document:
        with closing(connect()) as db:
            client = Client(HOSTS,timeout=25)
            now = datetime.now(ZONE)
            row = db.execute("SELECT * FROM reports WHERE id=? AND available<=?", (args.document,now.isoformat())).fetchone()
            if not row:
                parser.error("Report not published")
            document(db,client,row["id"],now)
            with db:
                db.execute("UPDATE reports SET wanted=2 WHERE id=?", (row["id"],))
    else:
        run(force=True, performance_only=args.performance_only, inbox_only=args.inbox_only,
            daily_briefs_only=args.daily_briefs_only)
