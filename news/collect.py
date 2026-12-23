"""Collect once per Kuwait morning. Atomically stage a frozen edition for 07:00."""
import argparse
import fcntl
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sources import DOMAINS, ROOT, country_relevance, extract
from transport import Client
from listings import NOISE, classify, generic, origin_hosts
from sectors import SCHEMA_VERSION as SECTOR_SCHEMA, primary_sector
from placement import fits, place, top_five
from article_text import headline, original_language
from reader import enrich, CACHE as READER_CACHE
from translations import CACHE as TRANSLATIONS, prepare
from duplicates import consolidate
from headlines import freeze_headlines, refine
from market_closes import refresh as refresh_closes

ZONE = ZoneInfo("Asia/Kuwait")
DATA = ROOT / "web/data"
FILE = DATA / "news.json"


def accepted(row):
    row["title"] = headline(row["title"])
    lang = original_language(row["title"], row.get("declaredLanguage", ""))
    if lang:
        row["language"] = lang
    return bool(lang)


def save_state(state, translations):
    freeze_headlines(state, translations)
    write_snapshot(state)


def write_snapshot(state):
    with tempfile.NamedTemporaryFile("w", dir=DATA, delete=False) as output:
        json.dump(state, output, ensure_ascii=False, indent=2)
        output.flush()
        os.fsync(output.fileno())
    os.replace(output.name, FILE)


def upgrade_sectors(state):
    if state.get("sectorSchema") == SECTOR_SCHEMA:
        return False
    for row in state["items"].values():
        title = row["title"]
        row["sector"] = None if re.search(NOISE, title, re.I) else primary_sector(title, row.get("tags", ""))
    state["sectorSchema"] = SECTOR_SCHEMA
    return True


def update_membership(state, rejected=()):
    items = state["items"]
    for key in rejected:
        items.pop(key, None)
    for edition in state["editions"]:
        for group in ("today", "archive"):
            edition[group] = [key for key in edition[group] if key in items]
        today = edition["today"]
        if len(edition["lead"]) != min(5, len(today)) or any(key not in today for key in edition["lead"]):
            edition["lead"] = top_five(items[key] for key in today)
        counts = Counter(items[key]["source"] for key in today)
        for source, check in edition["checks"].items():
            check["published"] = counts[source]
        archive = set(edition["archive"])
        edition["duplicateOf"] = {
            key: canonical for key, canonical in edition.get("duplicateOf", {}).items() if canonical in archive
        }


def check_reader_languages(state):
    copies = json.loads(READER_CACHE.read_text()) if READER_CACHE.exists() else {}
    rejected = {
        key for key, copy in copies.items()
        if copy.get("status") == "unsupported_language" and key in state["items"]
    }
    for edition in state["editions"]:
        for key in rejected.intersection(edition["today"]):
            check = edition["checks"][state["items"][key]["source"]]
            check["language_skipped"] = check.get("language_skipped", 0) + 1
    if rejected:
        update_membership(state, rejected)
    return rejected


def changed_routes(source, previous):
    # Older editions only recorded the primary route. The order of secondary
    # feeds matters when a publisher lists the same URL in several sections.
    return not previous or (
        previous.get("route") != source["morning_reader"]["route"]
        or previous.get("routes", [previous.get("route")]) != source["routes"]
    )


def collect(
    edition_date=None, cutoff_hour=6, rebuild=False, retry_incomplete=False, reselect=False, reader_only=False, collect_closes=True,
    sectors_only=False, refresh_sources=False,
):
    now = datetime.now(ZONE)
    cutoff = now.replace(hour=cutoff_hour, minute=0, second=0, microsecond=0)
    if edition_date:
        cutoff = datetime.combine(datetime.fromisoformat(edition_date).date(), cutoff.timetz())
        if cutoff > now:
            raise ValueError("Requested cutoff is in the future")
    elif now < cutoff:
        cutoff -= timedelta(days=1)
    date = cutoff.date().isoformat()
    start = cutoff - timedelta(days=1)
    oldest = cutoff - timedelta(days=7)
    register = json.loads((ROOT / "rebuild/sources.json").read_text())
    sources = [
        s
        for s in register["sources"]
        if s["desk"] == "market"
        and s.get("enabled")
        and s.get("morning_reader")
        and (not s.get("grant_expires_on") or s["grant_expires_on"] >= date)
    ]
    state = json.loads(FILE.read_text()) if FILE.exists() else {"items": {}, "editions": []}
    if upgrade_sectors(state) and FILE.exists():
        write_snapshot(state)
    if sectors_only:
        return True
    changed_titles = False
    rejected_titles = []
    for key, row in state["items"].items():
        cleaned = headline(row["title"])
        if not cleaned or cleaned != row["title"]:
            row["title"] = cleaned
            changed_titles = True
            if not accepted(row):
                rejected_titles.append(key)
    if rejected_titles:
        update_membership(state, rejected_titles)
    if reader_only and not state["editions"]:
        raise ValueError("No staged edition to enrich")
    if collect_closes and not reader_only and not refresh_sources:
        try:
            refresh_closes(date)
        except Exception:
            logging.exception("Keeping the last verified market report")
    existing = state["editions"]
    if not reader_only and existing and existing[-1]["date"] > date:
        raise ValueError("Will not replace a newer edition with a historical backfill")
    if existing and existing[-1]["date"] == date and not existing[-1].get("bilingual") and not (retry_incomplete or rebuild or refresh_sources):
        cutoff = datetime.fromisoformat(existing[-1]["cutoff"])
        start = datetime.fromisoformat(existing[-1]["windowStart"])
        oldest = cutoff - timedelta(days=7)
        reselect = True
    if reader_only or (existing and existing[-1]["date"] == date and not (rebuild or retry_incomplete or reselect or refresh_sources)):
        before = READER_CACHE.stat().st_mtime_ns if READER_CACHE.exists() else None
        enrich(state, sources, now, retry=reader_only)
        after = READER_CACHE.stat().st_mtime_ns if READER_CACHE.exists() else None
        if reader_only or changed_titles or before != after or not TRANSLATIONS.exists() or any("translatedHeadlines" not in e for e in existing):
            check_reader_languages(state)
            translations = prepare(state)
            readers = json.loads(READER_CACHE.read_text()) if READER_CACHE.exists() else {}
            consolidate(existing[-1], state["items"], translations, readers)
            save_state(state, translations)
        print(f"{date} already staged", flush=True)
        return True
    prior = [e for e in existing if e["date"] < date]
    if not edition_date and prior and start < datetime.fromisoformat(prior[-1]["cutoff"]) < cutoff:
        start = datetime.fromisoformat(prior[-1]["cutoff"])
    active = {s["id"] for s in sources}
    items = {
        k: v
        for k, v in state["items"].items()
        if v["source"] in active
        and datetime.fromisoformat(v["issued"]) > oldest - timedelta(days=1)
    }
    saved = {}
    if retry_incomplete or reselect or refresh_sources:
        if not existing or existing[-1]["cutoff"] != cutoff.isoformat():
            raise ValueError("Retry requires a completed run with the same cutoff")
        start = datetime.fromisoformat(existing[-1]["windowStart"])
        saved = existing[-1]["checks"]

    def retryable(s):
        last = saved.get(s["id"])
        if not last or (
            last.get("route") != s["morning_reader"]["route"] and s["id"] == "arab-times"
        ):
            return True
        if not last["ok"]:
            return any(
                code in last.get("error", "")
                for code in (
                    "curl:",
                    "HTTP Error 50",
                    "HTTP Error 52",
                    "timed out",
                    "Unapproved destination",
                )
            )
        return last.get("method") != "specialist" and last.get("dated", 0) == 0

    full_text_feeds = {}

    def fetch(s):
        stats = dict(
            route=s["morning_reader"]["route"],
            routes=s["routes"],
            method="specialist" if s["id"] in DOMAINS else "registered_route",
            candidates=0,
            undated=0,
            detail_errors=0,
            duplicate=0,
            below_gate=0,
            published=0,
        )
        rows = {}
        try:
            if s["id"] in DOMAINS:
                stream = extract(s, Client(DOMAINS[s["id"]]), oldest)
            else:
                stream = generic(
                    s, Client(origin_hosts(s), timeout=45 if retry_incomplete else 30), stats,
                    full_text_feeds=full_text_feeds,
                )
            for row in stream:
                if accepted(row):
                    rows[row["id"]] = row
                else:
                    reason = "language_skipped" if row["title"] else "invalid_headline"
                    stats[reason] = stats.get(reason, 0) + 1
            stats["ok"] = True
            if stats["method"] == "specialist":
                stats["candidates"] = len(rows)
        except Exception as exc:
            stats.update(ok=False, error=str(exc)[:240])
        stats["dated"] = len(rows)
        stats["in_window"] = sum(fits(r, start, cutoff) for r in rows.values())
        stats["boundary_date_only"] = sum(
            r["dateOnly"]
            and start.date() <= datetime.fromisoformat(r["issued"]).date() <= cutoff.date()
            and not fits(r, start, cutoff)
            for r in rows.values()
        )
        print(
            f"{s['id']}: {stats['in_window']} in window / {stats['dated']} dated; {stats.get('error','OK')}",
            flush=True,
        )
        return s["id"], list(rows.values()), stats

    checks = {key: dict(last) for key, last in saved.items() if key in active}
    for last in checks.values():
        last.update(duplicate=0, published=0, below_gate=0)
    if refresh_sources:
        batch = [s for s in sources if changed_routes(s, saved.get(s["id"]))]
    else:
        batch = [] if reselect else [s for s in sources if not retry_incomplete or retryable(s)]
    with ThreadPoolExecutor(max_workers=12 if retry_incomplete else 18) as pool:
        for key, rows, stats in pool.map(fetch, batch):
            if key in saved:
                stats["first_attempt"] = {
                    k: v
                    for k, v in saved[key].items()
                    if k in ("ok", "error", "candidates", "dated", "in_window")
                }
            checks[key] = stats
            for row in rows:
                issued = datetime.fromisoformat(row["issued"])
                if oldest <= issued <= now + timedelta(days=1) and (
                    row["dateOnly"] or issued <= now
                ):
                    items[row["id"]] = row
    if not any(s["ok"] for s in checks.values()):
        logging.error("All collection routes failed; previous edition retained")
        return False
    by_id = {s["id"]: s for s in sources}
    for key, item in list(items.items()):
        if not accepted(item):
            check = checks[item["source"]]
            check["language_skipped"] = check.get("language_skipped", 0) + 1
            del items[key]
            continue
        if item["source"] not in DOMAINS:
            markets, sector, materiality = classify(
                item["title"], item.get("tags", ""), by_id[item["source"]]
            )
            item.update(
                markets=markets or ["GL"],
                sector=sector,
                materiality=materiality,
                relevance=country_relevance(markets),
            )
        elif item["source"] == "federal-reserve":
            item.update(markets=["US"], relevance=country_relevance(["US"]))
    for key, check in checks.items():
        check["retained_in_window"] = sum(
            r["source"] == key and fits(r, start, cutoff) for r in items.values()
        )
    selection = place(items, start, cutoff, checks)
    edition = {
        "date": date,
        "availableAt": cutoff.replace(hour=7).isoformat(),
        "windowStart": start.isoformat(),
        "cutoff": cutoff.isoformat(),
        **selection,
        "checks": checks,
    }
    editions = prior[-1:] + [edition]
    state = {"version": 1, "sectorSchema": SECTOR_SCHEMA, "editions": editions, "items": items}
    update_membership(state)
    enrich(state, sources, now, full_text_feeds=full_text_feeds)
    check_reader_languages(state)
    titles = prepare(state, headlines_only=True)
    readers = json.loads(READER_CACHE.read_text()) if READER_CACHE.exists() else {}
    removed = consolidate(edition, items, titles, readers)
    print(f"Consolidated {len(removed)} cross-publisher copies", flush=True)
    translations = prepare(state)
    release = cutoff.replace(hour=7)
    # Headline editing is optional. Use the dedicated translation if the release is near.
    edit_deadline = release.timestamp() if now < release else None
    try:
        refine(state, titles, deadline=edit_deadline)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError):
        logging.exception("Using the offline translation for remaining headlines")
    edition["availableAt"] = max(datetime.now(ZONE), cutoff.replace(hour=7)).isoformat()
    edition["bilingual"] = True
    if existing and existing[-1]["date"] == date:
        edition["availableAt"] = existing[-1]["availableAt"]
        edition["translatedHeadlines"] = existing[-1].get("translatedHeadlines", {})
    save_state(state, translations)
    media = ROOT / "web/data/media"
    used = {Path(v["image"]["src"]).name for v in items.values() if v.get("image")}
    for image in media.glob("*"):
        if image.is_file() and image.name not in used:
            image.unlink()
    print(
        f"{date}: {len(edition['lead'])} leads, {len(edition['today'])} total published, {len(checks)} sources checked",
        flush=True,
    )
    return True


def run(**options):
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / ".collector.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if not (options.get("reader_only") or options.get("reselect") or options.get("edition_date") or options.get("sectors_only") or options.get("refresh_sources")):
                print("Another collector is running", flush=True)
                return True
            print("Waiting for the current collection before updating the edition", flush=True)
            fcntl.flock(lock, fcntl.LOCK_EX)
        return collect(**options)


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--reader-only", action="store_true", help="Backfill reader copy and photos for the staged edition and archive")
    args.add_argument("--schedule", action="store_true")
    args.add_argument("--update-sectors", action="store_true", help="Upgrade retained sector tags without fetching or reranking news")
    args.add_argument("--edition-date", help="Kuwait date ending the requested 24-hour window")
    args.add_argument("--cutoff-hour", type=int, choices=range(24), default=6)
    args.add_argument("--refresh-sources", action="store_true",
                      help="Fetch new or changed publisher feeds and rescore the existing edition at the same cutoff")
    args.add_argument(
        "--reselect",
        action="store_true",
        help="Reapply placement to retained headlines without fetching",
    )
    args.add_argument(
        "--retry-incomplete",
        action="store_true",
        help="Retry transient failures and listings with no dated entries, retaining verified results",
    )
    args.add_argument(
        "--rebuild",
        action="store_true",
        help="Replace this date after completing a fresh collection",
    )
    options = args.parse_args()
    if not options.schedule:
        raise SystemExit(
            0
            if run(
                edition_date=options.edition_date,
                cutoff_hour=options.cutoff_hour,
                rebuild=options.rebuild,
                retry_incomplete=options.retry_incomplete,
                reselect=options.reselect,
                reader_only=options.reader_only,
                sectors_only=options.update_sectors,
                refresh_sources=options.refresh_sources,
            )
            else 1
        )
    from research_reports import schedule as schedule_reports
    threading.Thread(target=schedule_reports, name="research-reports", daemon=True).start()
    from market_closes import schedule as schedule_closes
    threading.Thread(target=schedule_closes, name="market-closes", daemon=True).start()
    from group_news import schedule as schedule_group_news
    threading.Thread(target=schedule_group_news, name="group-news", daemon=True).start()
    while True:
        try:
            succeeded = run(collect_closes=False)
        except Exception:
            logging.exception("Collection failed")
            succeeded = False
        now = datetime.now(ZONE)
        next_run = now.replace(hour=6, minute=0, second=0, microsecond=0)
        if next_run <= now:
            next_run += timedelta(days=1)
        # Recheck the wall clock after sleep/resume. No network once the edition is staged.
        time.sleep(min(600 if succeeded else 300, max(1, (next_run - now).total_seconds())))
