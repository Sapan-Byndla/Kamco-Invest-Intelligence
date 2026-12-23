"""Import approved Kamco daily PDFs from a private, local drop folder."""
import hashlib
import io
import json
import logging
import os
import re
import stat
import tempfile
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote, unquote

from pypdf import PdfReader

import market_closes
import market_performance
from report_summary import AR_INDICES, AR_SECTORS, daily_rows, pdfium_pages

MAX_BYTES = 48_000_000
MENA = "MENA Markets Daily Report"
KUWAIT = "Kuwait Market Daily Report"
PDF_BASE = "https://www.kamcoinvest.com/sites/default/files/research/pdf/"
MONTHS = "يناير فبراير مارس أبريل مايو يونيو يوليو أغسطس سبتمبر أكتوبر نوفمبر ديسمبر".split()
AR_DATE = re.compile(r"(?<!\d)(\d{1,2}) +(" + "|".join(MONTHS) + r") +(\d{4})(?!\d)")


def _read(folder, name, *, metadata=False):
    # Open relative to the pinned directory and refuse links even if swapped after the scan.
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        limit = 8192 if metadata else MAX_BYTES
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError("Not a regular file within the size limit")
        raw = stream.read(limit + 1)
        if len(raw) != info.st_size or (not metadata and
                (not raw.startswith(b"%PDF-") or not raw.rstrip().endswith(b"%%EOF"))):
            raise ValueError("Incomplete or invalid file")
        return raw


def _metadata(folder, name, digest):
    """An optional sibling JSON may bind the exact bytes to Kamco's published links."""
    try:
        raw = _read(folder, name[:-4] + ".json", metadata=True)
    except FileNotFoundError:
        return None
    meta = json.loads(raw)
    if (not isinstance(meta, dict) or set(meta) != {"source", "pdf", "sha256"}
            or not all(isinstance(v, str) for v in meta.values()) or meta["sha256"] != digest):
        raise ValueError("Invalid report metadata or SHA-256 mismatch")
    node = re.fullmatch(r"https://(?:www\.)?kamcoinvest\.com/(?:ar/)?node/([1-9][0-9]{0,15})",
                        meta["source"])
    if not node or not meta["pdf"].startswith(PDF_BASE):
        raise ValueError("Not an official Kamco report link")
    # No subpaths, query strings, encoded traversal, control characters or redirects.
    filename = unquote(meta["pdf"][len(PDF_BASE):], errors="strict")
    if ".." in filename or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_(). -]{0,254}\.pdf", filename):
        raise ValueError("Invalid Kamco PDF filename")
    return node[1], meta["source"], PDF_BASE + quote(filename, safe="()")


def _arabic_date(text):
    # The Kuwait daily's embedded font maps these December glyphs to control codes
    # on both the cover and the Premier Market page. Reject unknown month encodings.
    dates = AR_DATE.findall(text.replace("د\tسم\x06", "ديسمبر"))
    if len(dates) != 1:
        raise ValueError("Expected one printed Arabic issue date")
    day, month, year = dates[0]
    return date(int(year), MONTHS.index(month) + 1, int(day))


def _identify(raw, today):
    reader = PdfReader(io.BytesIO(raw))
    if reader.is_encrypted or not 2 <= len(reader.pages) <= 64:
        raise ValueError("Unexpected daily PDF format")
    with closing(pdfium_pages(raw)) as pages:
        cover = next(pages)[1]
        if ("التقرير اليومي لأسواق الشرق الأوسط وشمال أفريقيا" in cover
                and "research@kamcoinvest.com" in cover):
            day = _arabic_date(cover)
            rows = daily_rows(reader.pages[0], MENA, "ar")
            if day > today or {r[0] for r in rows} != set(AR_INDICES):
                raise ValueError("Arabic MENA cover checks failed")
            return market_performance.SERIES_ID, MENA, "ar", day.isoformat(), len(reader.pages)
        if "التقرير اليومي لبورصة الكويت" in cover and "بحوث كامكو إنفست" in cover:
            day = _arabic_date(cover)
            detail = next(pages)[1]
            rows = daily_rows(reader.pages[0], KUWAIT, "ar")
            if (day > today or "مكونات السوق الأول" not in detail or _arabic_date(detail) != day
                    or {r[0] for r in rows} != set(AR_SECTORS)):
                raise ValueError("Arabic Kuwait cover and Premier Market checks failed")
            return 457, KUWAIT, "ar", day.isoformat(), len(reader.pages)
        dates = re.findall(market_closes.DATE, cover)
        if len(dates) != 1:
            raise ValueError("Expected exactly one issue date on the cover")
        day = datetime.strptime(dates[0], "%B %d, %Y").date()
        if day > today:
            raise ValueError("Future issue date")
        if MENA in cover and "research@kamcoinvest.com" in cover:
            # Verify all performance labels and both return columns. Some venues
            # may be closed, so only require a nonempty set of dated quotes.
            market_performance.cover_rows(cover, day.isoformat())
            stamp, quotes = market_closes.parse_report(raw)
            if stamp != day.isoformat() or not quotes:
                raise ValueError("MENA ticker checks failed")
            return market_performance.SERIES_ID, MENA, "en", day.isoformat(), len(reader.pages)
        if "Boursa Kuwait Daily Report" in cover and "Kamco Invest Research" in cover:
            detail = next(pages)[1]
            rows = daily_rows(reader.pages[0], KUWAIT, "en")
            if ("Boursa Kuwait - Premier Market" not in detail
                    or re.findall(market_closes.DATE, detail) != dates
                    or not rows or rows[0][0] != "All Share Market Index"):
                raise ValueError("Kuwait cover and Premier Market checks failed")
            return 457, KUWAIT, "en", day.isoformat(), len(reader.pages)
    raise ValueError("Unrecognized Kamco daily report")


def _cache(path, raw):
    path.parent.mkdir(exist_ok=True)
    if path.parent.is_symlink():
        raise ValueError("Unexpected PDF cache link")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(raw)
            tmp.flush()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def _register(db, data, folder, name, now):
    raw = _read(folder, name)
    digest = hashlib.sha256(raw).hexdigest()
    links = _metadata(folder, name, digest)
    key, source, pdf = links or (digest[:24], "inbox:" + digest, "/report-files/" + digest[:24])
    path = data / "pdf" / (digest + ".pdf")
    saved = db.execute("SELECT id,source,pdf FROM reports WHERE sha=?", (digest,)).fetchone()
    if saved:
        if links and tuple(saved) != links:
            raise ValueError("PDF fingerprint already registered to different links")
        if not path.is_file():
            _cache(path, raw)
        return 0
    series, title, language, day, count = _identify(raw, now.date())
    if links:
        suffix = re.search(r"_(ar|en)_?\.pdf$", pdf, re.I)
        if ((suffix and suffix[1].lower() != language)
                or ("MENA%20Markets%20Daily" in pdf and title != MENA)
                or ("dmr_mastercopy" in pdf and title != KUWAIT)):
            raise ValueError("Kamco PDF link conflicts with document language or series")
    # A listing may have been registered before its PDF became reachable. Fill
    # only that same node, language, day and series, never overwrite a known file.
    for row in db.execute("""SELECT r.id,r.source,r.day,r.language,r.pdf,r.sha,s.series FROM reports r
                            LEFT JOIN series_issues s ON s.id=r.id
                            WHERE r.id=? OR r.source=? OR r.pdf=?""", (key, source, pdf)):
        if (not links or tuple(row[:4]) != (key, source, day, language)
                or row[4] not in (None, pdf) or row[5] is not None or row[6] not in (None, series)):
            raise ValueError("Existing Kamco report conflicts with the supplied node or PDF")
    if db.execute("""SELECT 1 FROM reports r JOIN series_issues s ON s.id=r.id
                     WHERE s.series=? AND r.day=? AND r.language=? AND r.sha IS NOT NULL""",
                  (series, day, language)).fetchone():
        raise ValueError("Different PDF already registered for this series and day")
    _cache(path, raw)
    visible = now.replace(hour=7, minute=0, second=0, microsecond=0).isoformat()
    with db:
        db.execute("""INSERT INTO reports(id,source,title,day,language,available,pdf,sha,pages,wanted,checked)
                      VALUES(?,?,?,?,?,?,?,?,?,1,?)
                      ON CONFLICT(id) DO UPDATE SET pdf=excluded.pdf,sha=excluded.sha,pages=excluded.pages,
                        checked=excluded.checked,wanted=max(reports.wanted,1),error=NULL,retry=0
                      WHERE reports.sha IS NULL""",
                   (key, source, title + " - " + language.title(), day, language, visible, pdf,
                    digest, count, now.date().isoformat()))
        # An official listing takes precedence when the site is available again.
        db.execute("INSERT OR IGNORE INTO series_issues VALUES(?,?,?,?)",
                   (series, key, visible, 0 if links else 100))
    logging.info("Imported Kamco %s (%s) for %s", title, language, day)
    return 1


def ingest(db, data: Path, now) -> int:
    """Leave deposited originals untouched. Never infer a date or title from a filename."""
    now = now.astimezone(market_closes.ZONE)
    inbox = data / "inbox"
    total = 0
    try:
        inbox.mkdir(mode=0o700, exist_ok=True)
        folder = os.open(inbox, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        logging.warning("Kamco report inbox unavailable: %s", exc)
        return 0
    try:
        with os.scandir(folder) as entries:
            for item in entries:
                if not item.name.lower().endswith(".pdf"):
                    continue
                try:
                    if item.is_file(follow_symlinks=False):
                        total += _register(db, data, folder, item.name, now)
                except Exception as exc:
                    logging.warning("Kamco inbox skipped %r: %s", item.name, exc)
    finally:
        os.close(folder)
    return total
