"""Prepare permitted Group News reader text and lead photos from each article page."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit

import arab_times
from listings import origin_hosts
from article_text import original_language
from reader import article_metadata, extract_body, lead_photo, zawya_press_release
from translations import translate_batch
from sources import ROOT, parse_html
from transport import Client

FIELDS = ("collect_article", "fetch_photo", "cache_photo", "display_photo")


def translate_paragraphs(lines, src, dst):
    translated = translate_batch(lines, src, dst)
    if dst != "ar":
        return translated
    # Long newspaper columns can come back entirely in English. Retry just
    # those passages in shorter clauses, keeping dates and figures intact.
    for i, result in enumerate(translated):
        if len(re.findall("[A-Za-z]", result)) <= max(8, len(re.findall("[\u0600-\u06ff]", result)) // 2):
            continue
        clauses = re.split(r"(?<=[,;:.!?])\s+|\s+(?=which |while |following |and |including )", lines[i])
        chunks = [chunk for clause in clauses for chunk in re.findall(r"(?:\S+\s*){1,14}", clause)]
        retry = " ".join(translate_batch(chunks, src, dst))
        numbers = re.compile(r"\d+(?:[.,]\d+)*")
        if (numbers.findall(retry) == numbers.findall(lines[i])
                and len(re.findall("[\u0600-\u06ff]", retry)) > len(re.findall("[\u0600-\u06ff]", result))):
            translated[i] = retry
    return translated


def photo_sources(day, *, kind="photo", fields=FIELDS):
    by_host = {}
    for source in json.loads((ROOT / "rebuild/sources.json").read_text())["sources"]:
        reader = source.get("morning_reader", {})
        if (not source.get("enabled") or not reader.get("content", {}).get(kind)
                or (source.get("grant_expires_on") or "9999") < day
                or not all(source["permissions"].get(f) in ("documented", "owner_reported") for f in fields)):
            continue
        for host in origin_hosts(source) | set(reader.get("article_hosts", [])):
            by_host[host] = source
    return by_host


def article_page(row, source, client):
    url = row["url"]
    doc = parse_html(client.retrieve(url))
    # Al Rai's AMP and canonical routes share a numeric article identifier.
    amp = re.fullmatch(r"/ampArticle/(\d+)", urlsplit(url).path)
    if source["id"] == "al-rai" and amp:
        page = urljoin(url, doc.xpath('string(//link[@rel="canonical"]/@href)'))
        if (urlsplit(page).netloc == urlsplit(url).netloc
                and urlsplit(page).path.split("/")[:3] == ["", "article", amp[1]]):
            url = page
    record = article_metadata(doc, url, source["id"])
    return doc, record, {**row, "url": url}


def refresh(stories, data, now, *, include_body=False, paper_items=None):
    if paper_items is None:
        paper_items = {}
    day = now.date().isoformat()
    photo_hosts = photo_sources(day)
    body_hosts = photo_sources(day, kind="body", fields=("collect_article", "store_body", "display_body")) if include_body else {}
    media = data / "group-media"
    groups = defaultdict(list)
    renew = (now + timedelta(days=1)).isoformat()
    for row in stories:
        host = urlsplit(row["url"]).hostname
        photo_source, body_source = photo_hosts.get(host), body_hosts.get(host)
        if body_source and body_source["id"] == "zawya" and zawya_press_release(row["url"]):
            body_source = None
        source = photo_source or body_source
        image, body = row.get("image", {}), row.get("body", {})
        if not photo_source:
            row.pop("image", None)
            row["photoStatus"] = "no_current_grant"
        if include_body and not body_source:
            row.pop("body", None)
            row["bodyStatus"] = "no_current_grant"
        need_photo = photo_source and not (
            image.get("source") == photo_source["id"] and image.get("expiresAt", "") > renew
            and (media / Path(image["src"]).name).is_file())
        if arab_times.is_paper(row["url"]) and row.get("noPhotoUntil", "") > renew:
            need_photo = False
        need_body = body_source and not (
            body.get("source") == body_source["id"] and body.get("expiresAt", "") > renew and body.get(row["language"]))
        if need_photo or need_body:
            groups[source["id"]].append((row, source, need_photo, need_body))

    def process(batch):
        source = batch[0][1]
        reader = source["morning_reader"]
        cdns = set(reader.get("asset_hosts", [])) | set(reader["content"].get("asset_hosts", []))
        client = Client(origin_hosts(source) | set(reader.get("article_hosts", [])) | cdns,
                        timeout=125 if source["id"] == "arab-times" else 22, media_hosts=cdns)
        days = min(reader["cache_days"], source.get("retention_days") or reader["cache_days"])
        expiry = (now + timedelta(days=days)).isoformat()
        for row, _, photo, body in batch:
            try:
                paper = None
                if source["id"] == "arab-times" and arab_times.is_paper(row["url"]):
                    paper = arab_times.reader_copy(client, row, paper_items)
                else:
                    doc, record, page_row = article_page(row, source, client)
            except Exception as err:
                for enabled, field, status in [(photo, "image", "photoStatus"), (body, "body", "bodyStatus")]:
                    if enabled:
                        row.pop(field, None)
                        row[status] = str(err)[:180]
                continue
            if photo:
                issues = set()
                try:
                    if paper:
                        image = arab_times.store_photo(paper, media, row["url"], reader["content"])
                        if not image:
                            row["noPhotoUntil"] = expiry
                    else:
                        image = lead_photo(doc, record, page_row, source, client, issues,
                                           media=media, route="/group-media/")
                except Exception as err:
                    issues.add(str(err)[:180])
                    image = None
                if image:
                    row["image"] = dict(image, source=source["id"], expiresAt=expiry)
                else:
                    row.pop("image", None)
                row["photoStatus"] = "cached" if image else ", ".join(sorted(issues)) or "no_article_photo"
            if body:
                try:
                    if paper:
                        lines, author = paper["paragraphs"], paper["author"]
                    else:
                        lines, author = extract_body(doc, record, page_row, source)
                    if not lines or original_language(" ".join(lines)[:2000], row["language"]) != row["language"]:
                        raise ValueError("Full publisher text unavailable")
                    old = row.get("body", {})
                    copy = old if old.get(row["language"]) == lines else {}
                    row["body"] = {**copy, row["language"]: lines, "author": author,
                                   "source": source["id"], "expiresAt": expiry}
                    row["bodyStatus"] = "cached"
                except Exception as err:
                    row.pop("body", None)
                    row["bodyStatus"] = str(err)[:180]
    with ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(process, groups.values()))
    if include_body:
        for row in stories:
            body = row.get("body")
            src = row["language"]
            dst = "ar" if src == "en" else "en"
            if body and body.get(src) and not body.get(dst):
                try:
                    translated = translate_paragraphs(body[src], src, dst)
                    if len(translated) == len(body[src]) and all(t.strip() for t in translated):
                        body[dst] = translated
                except (RuntimeError, OSError, ValueError):
                    row["bodyStatus"] = "translation_pending"


def prune(data, editions):
    used = {Path(r["image"]["src"]).name for e in editions for r in e["stories"] if r.get("image")}
    for asset in (data / "group-media").glob("*.jpg"):
        if asset.name not in used:
            asset.unlink(missing_ok=True)
