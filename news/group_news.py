"""Search worldwide news for the Group desk once per Kuwait morning."""
import fcntl
import getpass
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
from zoneinfo import ZoneInfo

import arab_times
import group_photos
import group_publishers
from duplicates import signature
from article_text import headline, original_language
from headlines import valid_translation
from translations import translate_batch

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "web/data"
ZONE = ZoneInfo("Asia/Kuwait")
ARABIC = re.compile(r"[\u0600-\u06ff]")


def settings():
    return json.loads((ROOT / "rebuild/sources.json").read_text())["group_news"]


def normalized(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[\u064b-\u065f\u0670\u0640]", "", text)
    return " ".join(re.findall(r"[^\W_]+", re.sub("[أإآٱ]", "ا", text)))


def entities_in(text, entities):
    text = normalized(text)
    matches = []
    for entity in entities:
        for alias in entity["aliases"]:
            prefix = "[وفبلك]?" if ARABIC.search(alias) else ""
            if re.search(r"(?<!\w)" + prefix + re.escape(normalized(alias)) + r"(?!\w)", text):
                matches.append(entity["id"])
                break
    return matches


def publisher_url(raw, excluded):
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower().rstrip(".")
        if (parts.scheme not in ("https", "http") or parts.username is not None
                or parts.password is not None or parts.port not in (None, 80, 443)
                or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]+", host)
                or parts.path in ("", "/") or re.search(r"[\s\\]", raw)
                or host.endswith((".internal", ".local", ".localhost"))):
            return None
    except (TypeError, ValueError):
        return None
    if any(host == domain or host.endswith("." + domain) for domain in excluded):
        return None
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}]
    fragment = parts.fragment if arab_times.is_paper(raw) else ""
    return urlunsplit((parts.scheme, host, parts.path, urlencode(query), fragment))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def search_page(entity, lang, start, end, key, page):
    aliases = [a for a in entity["aliases"] if bool(ARABIC.search(a)) == (lang == "ar")]
    terms = " OR ".join(f'"{a}"' for a in aliases)
    params = urlencode(dict(query=terms, language=lang, page_size=20, page_number=page,
                            start_date=start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            end_date=(end + timedelta(seconds=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
    request = Request("https://api.currentsapi.services/v2/search?" + params,
                      headers={"Authorization": "Bearer " + key, "User-Agent": "KamcoIntelligence/1.0"})
    try:
        with build_opener(NoRedirect).open(request, timeout=20) as response:
            payload = json.loads(response.read(2_000_001))
    except HTTPError as err:
        raise RuntimeError(f"Search provider HTTP {err.code}") from None
    except (URLError, OSError, ValueError):
        raise RuntimeError("Search provider unavailable or invalid response") from None
    if not isinstance(payload, dict) or payload.get("status") != "ok" or not isinstance(payload.get("news"), list):
        raise RuntimeError("Invalid Currents search response")
    return payload["news"]



def search(entity, lang, start, end, key):
    rows = []
    seen = set()
    page = 1
    while True:
        batch = search_page(entity, lang, start, end, key, page)
        rows.extend(batch)
        if len(batch) < 20:
            return rows
        ids = {r.get("id") or r.get("url") for r in batch}
        if not ids - seen:
            raise RuntimeError("Currents repeated a result page")
        seen.update(ids)
        page += 1


def article(row, config, start, end, query_language):
    url = publisher_url(row.get("url") or "", config["exclude_official_domains_and_subdomains"])
    title = headline(row.get("title") or "")
    excerpt = headline(row.get("description") or "")
    try:
        published = datetime.fromisoformat(row.get("published") or "")
        if not published.tzinfo or not start < published <= end:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    matches = entities_in(title + " " + excerpt, config["entities"])
    language = original_language(title, query_language)
    if not language and excerpt:
        language = original_language(title + ". " + excerpt, query_language)
    if not url or not title or not language or not matches or row.get("language") != language:
        return None
    return dict(url=url, title=title, publisher=urlsplit(url).hostname.removeprefix("www."), language=language, entities=matches,
                issued=published.astimezone(ZONE).isoformat())


def merge(rows):
    def priority(row):
        return (row.get("discovery") == "direct", row.get("provider") == "kuwait-times",
                row["issued"], row["url"])

    kept, urls = [], {}
    for row in sorted(rows, key=priority, reverse=True):
        keys = [row["url"], *row.get("alternateUrls", [])]
        known = {id(urls[k]) for link in keys if (k := url_identity(link)) in urls}
        matches = [r for r in kept if id(r) in known or same_story(row, r)]
        if matches:
            winner = matches[0]
            absorbed = matches[1:] + [row]
            for other in matches[1:]:
                kept.remove(other)
        else:
            winner = dict(row)
            kept.append(winner)
            absorbed = []
        aliases = set(winner.get("alternateUrls", []))
        for other in absorbed:
            winner["entities"] = sorted(set(winner["entities"]) | set(other["entities"]))
            aliases.update([other["url"], *other.get("alternateUrls", [])])
            if url_identity(winner["url"]) == url_identity(other["url"]):
                fields = ["image", "body", "leadTerms", "copySketch"]
                if winner["title"] == other["title"]:
                    fields.extend(["ar", "en"])
                for field in fields:
                    if other.get(field) and not winner.get(field):
                        winner[field] = other[field]
        aliases.discard(winner["url"])
        if aliases:
            winner["alternateUrls"] = sorted(aliases)
        for link in [winner["url"], *aliases]:
            urls[url_identity(link)] = winner
    return sorted(kept, key=lambda r: (r["issued"], r["url"]), reverse=True)


def url_identity(url):
    parts = urlsplit(url)
    host = parts.hostname.removeprefix("www.")
    path = unquote(parts.path).rstrip("/")
    if arab_times.is_paper(url):
        return (host, path, parts.fragment)
    if host in ("kuwaittimes.com", "beta.kuwaittimes.com"):
        match = re.match(r"/article/(\d+)(?:/|$)", path)
        if match:
            return ("kuwaittimes.com", match[1])
    return (host, path.removesuffix("/amp"), parts.query)


def financial_event(row):
    """Match the issuer, financial event, currency amount and reporting period or deal terms."""
    title = (row["title"] if row["language"] == "en" else row.get("en", "")).casefold()
    amount = re.search(r"(kwd|kd|usd|\$)\s*([\d,]+(?:\.\d+)?)\s*(billion|bln|bn|million|mln|mn|m)\b", title)
    if not amount or re.search(r"\b(?:guidance|expects?|forecasts?|plans?|proposes?|targets?)\b", title):
        return None
    currency, value, scale = amount.groups()
    amount_key = (currency in ("kwd", "kd"), value.replace(",", ""), scale.startswith("b"))
    if re.search(r"\b(profits?|earnings|income)\b", title):
        periods = (r"9m|nine months", r"first half|six months|h1", r"q1|first.quarter",
                   r"q2|second.quarter", r"q3|third.quarter", r"q4|fourth.quarter", r"full.year|annual")
        period = next((i for i, pattern in enumerate(periods) if re.search(r"\b(?:" + pattern + r")\b", title)), None)
        if period is not None:
            return ("results", amount_key, period, bool(re.search(r"\bloss", title)))
    if re.search(r"\b(bonds?|notes|sukuk)\b", title):
        cover = re.search(r"\b(\d+\.\d+)\s*(?:x|times)\b", title)
        if cover:
            return ("issuance", amount_key, cover[1])
    return None


def same_story(left, right):
    def issued(r):
        dt = datetime.fromisoformat(r["issued"])
        return dt if dt.tzinfo else dt.replace(tzinfo=ZONE)

    if abs(issued(left) - issued(right)) > timedelta(days=3):
        return False
    if normalized(left["title"]) == normalized(right["title"]):
        return True
    if not set(left["entities"]).intersection(right["entities"]):
        return False
    if abs(issued(left) - issued(right)) <= timedelta(hours=36):
        fact = financial_event(left)
        if fact and fact == financial_event(right):
            # A shared corporate group can have several issuers reporting on the same day.
            if set(left["entities"]) == set(right["entities"]):
                return True
        a, b = (set(r.get("leadTerms", [])) for r in (left, right))
        overlap = len(a & b)
        if overlap >= 26 and overlap >= .43 * min(len(a), len(b)) and overlap >= .28 * len(a | b):
            return True
    # Compare a sketch of the opening copy, excluding recurring end-of-release boilerplate.
    a, b = (set(r.get("copySketch", [])) for r in (left, right))
    if len(a & b) >= 8 and len(a & b) >= .32 * min(len(a), len(b)):
        return True
    def terms(r):
        title = r["title"] if r["language"] == "en" else r.get("en", "")
        title = re.sub(r"(?<=\d)(?:mln|mn|m)\b", " million", title, flags=re.I)
        return signature(re.sub(r"\b(?:kwd|kd)\b", "dinar", title, flags=re.I))
    a, b = terms(left), terms(right)
    common = a & b
    if len(common - {"burgan", "bank", "capital", "kamco", "invest", "kipco", "kuwait"}) < 4:
        return False
    if {t for t in a if t[0].isdigit()} != {t for t in b if t[0].isdigit()}:
        return False
    opposed = {"not", "denies", "rejects", "proposed", "plans", "proposes", "seeks", "falls", "rises"}
    if (a & opposed) != (b & opposed):
        return False
    return len(common) / len(a | b) >= .67 or (common == min((a, b), key=len) and len(common) / max(len(a), len(b)) >= .58)


def lead_terms(text, lang="en"):
    # Keep a fingerprint of the opening passage, including for syndicated articles
    # whose text the reader cannot republish. Arabic uses the existing local translator.
    excerpt = text[:1000].rsplit(" ", 1)[0]
    if lang == "ar" and excerpt:
        excerpt = translate_batch([excerpt], "ar", "en")[0]
    generic = {"with", "that", "which", "through", "kuwait", "bank", "burgan", "company",
               "kamco", "kipco", "group", "kuwaiti", "this", "investment", "under", "also", "invest", "from"}
    words = {t.rstrip("s") for t in signature(excerpt) if len(t) > 3} - generic
    return sorted(hashlib.blake2s(w.encode(), digest_size=6).hexdigest() for w in words)


def copy_sketch(text):
    words = normalized(text).split()[:180]
    return sorted({hashlib.blake2s(" ".join(words[i:i+5]).encode(), digest_size=6).hexdigest()
                   for i in range(len(words)-4)})[:40]


def localize(rows):
    for src, dst in (("en", "ar"), ("ar", "en")):
        batch = [r for r in rows if r["language"] == src and not r.get(dst)]
        if batch:
            translated = translate_batch([r["title"] for r in batch], src, dst)
            for row, candidate in zip(batch, translated, strict=True):
                if valid_translation(row["title"], candidate, dst):
                    row[dst] = candidate


def prepare_stories(candidates, config, translate, editions=()):
    # Older editions can supply matching evidence for previously seen URLs.
    known_terms = {}
    for edition in editions:
        for story in edition["stories"]:
            if story.get("leadTerms"):
                known_terms[story["url"]] = story["leadTerms"]
            elif story.get("body", {}).get("en"):
                known_terms[story["url"]] = lead_terms(" ".join(story["body"]["en"]))
    for row in candidates:
        # Old archive records can predate the four-name watchlist and copy fingerprints.
        if not row.get("leadTerms") and row["url"] in known_terms:
            row["leadTerms"] = known_terms[row["url"]]
        mentions = entities_in(row["title"], config["entities"])
        row["entities"] = sorted(set(row["entities"]) | set(mentions))
        if not row.get("copySketch") and row.get("body", {}).get(row["language"]):
            row["copySketch"] = copy_sketch(" ".join(row["body"][row["language"]]))
    rows = merge(candidates)
    translate(rows)
    return merge(rows)  # Bilingual titles can identify additional syndicated versions.


def read(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def save(path, value):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(value, f, ensure_ascii=False)
    os.replace(f.name, path)


def currents_batch(data, config, key, now, start, cutoff, last, lookup):
    if not key:
        raise RuntimeError("Currents API key unavailable")
    progress = data / ".group-queries.json"
    checkpoint = read(progress, {})
    if checkpoint.get("cutoff") != cutoff.isoformat() or checkpoint.get("archiveFrom") != config["archive_from"]:
        checkpoint = {"cutoff": cutoff.isoformat(), "archiveFrom": config["archive_from"], "queries": {}}
    horizon = now.replace(microsecond=0) - timedelta(days=30) + timedelta(minutes=5)
    floor = datetime.fromisoformat(checkpoint.setdefault("horizon", horizon.isoformat()))
    archive = datetime.fromisoformat(config["archive_from"]).replace(tzinfo=ZONE) - timedelta(microseconds=1)
    previous_checks = last.get("checks", {})
    prior_entities = {k.split("|")[1] for k in previous_checks if k.count("|") == 2}
    for entity in config["entities"]:
        # A new watch name receives its own available historical search on upgrade.
        cursor = max(floor, archive if prior_entities and entity["id"] not in prior_entities else start)
        while cursor < cutoff:
            end = min(cursor + timedelta(days=6), cutoff)
            for lang in ("en", "ar"):
                pair = f"{cursor.isoformat()}|{entity['id']}|{lang}"
                if pair in checkpoint["queries"]:
                    continue
                hits = lookup(entity, lang, cursor, end, key)
                rows = [dict(r, discovery="currents", copySketch=copy_sketch(hit.get("description") or ""),
                             leadTerms=lead_terms(hit.get("description") or "", lang)) for hit in hits
                        if (r := article(hit, config, cursor, end, lang))]
                checkpoint["queries"][pair] = {"returned": len(hits), "stories": rows, "end": end.isoformat()}
                save(progress, checkpoint)
            cursor = end
    return checkpoint["queries"]


def collect(data, config, key, now, lookup=search, translate=localize, *, edition_date=None,
            cutoff_hour=6, direct_lookup=group_publishers.search, retry_incomplete=False):
    cutoff = now.replace(hour=cutoff_hour, minute=0, second=0, microsecond=0)
    if edition_date:
        cutoff = datetime.combine(datetime.fromisoformat(edition_date).date(), cutoff.timetz())
        if cutoff > now:
            raise ValueError("Requested cutoff is in the future")
    if now < cutoff:
        return "Next search at 06:00 Kuwait"
    date = cutoff.date().isoformat()
    file = data / "group-news.json"
    editions = read(file, [])
    history = config["archive_from"]
    beginning = datetime.fromisoformat(history).replace(tzinfo=ZONE) - timedelta(microseconds=1)
    last = editions[-1] if editions else {}
    current = last.get("archiveFrom") == history
    if last.get("date", "") > date:
        raise ValueError("A newer Group News edition is already published")
    if not edition_date and current and last["date"] == date:
        cutoff = datetime.fromisoformat(last["cutoff"])
    previous = last.get("providers", {}) if current else {}
    specs = {spec["id"]: spec for spec in config.get("direct_publishers", [])}
    enabled = {s["id"] for s in json.loads((ROOT / "rebuild/sources.json").read_text())["sources"]
               if s.get("enabled") and (s.get("grant_expires_on") or "9999") >= date
               and all(s["permissions"].get(p) in ("owner_reported", "documented")
                       for p in ("collect_listing", "collect_article", "store_headline", "display_headline"))}
    specs = {k: v for k, v in specs.items() if k in enabled}
    if not key and not specs:
        return "Currents API key unavailable"
    providers = ["currents", *specs]
    state_file = data / ".group-providers.json"
    state = read(state_file, {})
    if state.get("cutoff") != cutoff.isoformat() or state.get("archiveFrom") != history:
        state = {"cutoff": cutoff.isoformat(), "archiveFrom": history, "providers": {}}
    batches = state["providers"]
    work = {}
    summary = dict(previous)
    for name in providers:
        if previous.get(name, {}).get("through") == cutoff.isoformat():
            continue
        batch = batches.setdefault(name, {})
        if batch.get("done") or (not retry_incomplete and batch.get("retryAt", "") > now.isoformat()):
            continue
        through = previous.get(name, {}).get("through")
        if name == "currents" and not through and current and not previous:
            through = last.get("cutoff")
        start = max(beginning, datetime.fromisoformat(through) - timedelta(days=1)) if through else beginning
        if edition_date and name == "currents":
            start = cutoff - timedelta(days=1)
        work[name] = datetime.fromisoformat(batch.setdefault("start", start.isoformat()))
    if not work and not any(v.get("done") and previous.get(k, {}).get("through") != cutoff.isoformat()
                            for k, v in batches.items()):
        complete = all(previous.get(n, {}).get("through") == cutoff.isoformat() for n in providers)
        return "Edition already staged" if complete else "Waiting to retry Group News search"

    checks = dict(last.get("checks", {})) if current else {}
    fresh, progressed = [], False
    # Keep extracted newspaper content in memory until the usual reader grant
    # and expiry checks. Checkpoints contain headlines and fingerprints only.
    paper_items = {}
    with ThreadPoolExecutor(max_workers=len(providers)) as pool:
        jobs = {}
        for name, start in work.items():
            if name == "currents":
                jobs[name] = pool.submit(currents_batch, data, config, key, now, start, cutoff, last, lookup)
            else:
                jobs[name] = pool.submit(direct_lookup, specs[name], start, cutoff, batches[name].get("pending"))
        for name, job in jobs.items():
            batch = batches[name]
            try:
                if name == "currents":
                    queries = job.result()
                    batch["stories"] = [r for q in queries.values() for r in q["stories"]]
                    batch["checks"] = {k: {"returned": q["returned"], "accepted": len(q["stories"]), "end": q["end"]}
                                       for k, q in queries.items()}
                    failures = {}
                else:
                    hits, failures = job.result()
                    accepted = []
                    for hit in hits:
                        row = article(hit, config, work[name], cutoff, hit["language"])
                        if row:
                            if name == "arab-times" and hit.get("paper"):
                                paper_items[row["url"]] = hit["paper"]
                            accepted.append(dict(row, publisher=specs[name]["name"], provider=name,
                                                 discovery="direct", copySketch=copy_sketch(hit["description"]),
                                                 leadTerms=lead_terms(hit["description"], hit["language"])))
                    batch.setdefault("stories", []).extend(accepted)
                    batch["checked"] = batch.get("checked", 0) + len(hits)
                    batch["pending"] = list(failures)
                progressed = True
                if failures:
                    raise RuntimeError(f"{len(failures)} article pages pending: {next(iter(failures.values()))}")
                batch["done"] = True
                batch.pop("error", None)
            except Exception as error:
                batch["error"] = str(error)[:220]
                batch["retryAt"] = (now + timedelta(hours=1)).isoformat()
            save(state_file, state)
    for name, batch in batches.items():
        if name not in providers:
            continue
        fresh.extend(batch.get("stories", []))
        if "checks" in batch:
            checks = batch["checks"]
        status = {k: batch[k] for k in ("start", "checked", "error") if k in batch}
        status["accepted"] = len(batch.get("stories", []))
        if batch.get("done"):
            status["through"] = cutoff.isoformat()
        elif previous.get(name, {}).get("through"):
            status["through"] = previous[name]["through"]
        summary[name] = status
    if not (progressed or fresh or any(b.get("done") for b in batches.values())):
        errors = "; ".join(f"{k}: {b['error']}" for k, b in batches.items() if b.get("error"))
        if not key and not specs:
            return errors
        raise RuntimeError(errors or "Group News searches unavailable")
    historical = [] if current else read(ROOT / "rebuild/group-history.json", [])
    historical = [r for r in historical if history <= r["issued"][:10] < date]
    rows = prepare_stories(last.get("stories", []) + historical + fresh, config, translate, editions)
    group_photos.refresh(rows, data, now, include_body=True, paper_items=paper_items)
    release = max(cutoff.replace(hour=7), now, datetime.now(ZONE))
    edition = {"date": date, "availableAt": release.isoformat(), "stories": rows,
               "archiveFrom": history, "cutoff": cutoff.isoformat(), "checks": checks, "providers": summary}
    visible = [e for e in editions if e.get("availableAt", "") <= now.isoformat()]
    editions = visible[-1:] + [edition]
    save(file, editions)
    group_photos.prune(data, editions)
    if all(summary.get(n, {}).get("through") == cutoff.isoformat() for n in providers):
        state_file.unlink(missing_ok=True)
        (data / ".group-queries.json").unlink(missing_ok=True)
    outcomes = ", ".join(f"{n}: {summary[n].get('error') or str(summary[n]['accepted']) + ' accepted'}"
                         for n in providers if n in summary)
    return f"{date}: {len(rows)} distinct archive stories ({outcomes})"


def currents_key():
    key = os.environ.get("CURRENTS_API_KEY")
    if key or sys.platform != "darwin":
        return key
    result = subprocess.run(
        ["/usr/bin/security", "find-generic-password", "-a", getpass.getuser(),
         "-s", "Kamco Invest Intelligence - Currents", "-w"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=10,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def run(photos_only=False, reader_only=False, edition_date=None, cutoff_hour=6, retry_incomplete=False):
    DATA.mkdir(exist_ok=True)
    with (DATA / ".group.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "Group News search already running"
        if photos_only or reader_only:
            file = DATA / "group-news.json"
            editions = read(file, [])
            if not editions:
                return "No Group News edition to update"
            rows = editions[-1]["stories"]
            if reader_only:
                rows = prepare_stories(rows, settings(), localize, editions)
                editions[-1]["stories"] = rows
            group_photos.refresh(rows, DATA, datetime.now(ZONE), include_body=reader_only)
            save(file, editions)
            group_photos.prune(DATA, editions)
            if reader_only:
                return f"{sum(bool(r.get('body')) for r in rows)}/{len(rows)} Group News stories have full text"
            return f"{sum(bool(r.get('image')) for r in rows)}/{len(rows)} Group News articles have cached photos"
        return collect(DATA, settings(), currents_key(), datetime.now(ZONE), edition_date=edition_date,
                       cutoff_hour=cutoff_hour, retry_incomplete=retry_incomplete)


def schedule():
    last_status = ""
    while True:
        try:
            status = run()
        except Exception as err:
            status = str(err) if isinstance(err, RuntimeError) else "Group News collection failed"
        if status != last_status:
            print("Group News:", status, flush=True)
            last_status = status
        now = datetime.now(ZONE)
        next_run = now.replace(hour=6, minute=0, second=0, microsecond=0)
        if next_run <= now:
            next_run += timedelta(days=1)
        time.sleep(min(600, max(1, (next_run - now).total_seconds())))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--edition-date", help="Kuwait date ending a 24-hour search window")
    parser.add_argument("--cutoff-hour", type=int, choices=range(24), default=6)
    parser.add_argument("--photos-only", action="store_true")
    parser.add_argument("--retry-incomplete", action="store_true", help="Retry failed Group News sources now")
    parser.add_argument("--reader-only", action="store_true")
    print(run(**vars(parser.parse_args())))
