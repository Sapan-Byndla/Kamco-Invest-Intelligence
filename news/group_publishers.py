"""Discover Group News through the publishers' own public archives."""
import re
from datetime import timedelta
from urllib.parse import quote, unquote, urlencode, urlsplit

from lxml import etree

import arab_times
from listings import article_meta, canonical, timestamp
from reader import article_metadata, container, paragraphs
from sources import parse_html
from transport import Client


def sitemap(client, url, kind):
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
    root = etree.fromstring(client.retrieve(url, limit=12_000_000), parser)
    if etree.QName(root).localname != kind or not len(root):
        raise ValueError(f"Unexpected or empty {kind}")
    return root


def month_maps(index, source_id, start, end):
    month = (start + timedelta(microseconds=1)).date().replace(day=1)
    maps = []
    links = index.xpath('./*/s:loc/text()', namespaces={'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'})
    while month <= end.date():
        if source_id in ("kuwait-times", "arab-times"):
            patterns = [rf"/sitemaps/{month:%Y/%m}/sitemap_\d+\.xml"]
        else:
            patterns = [rf"/sitemaps/{lang}/article-{month.year}-{month.month}\.xml" for lang in ("en", "ar")]
        for pattern in patterns:
            selected = [url for url in links if re.fullmatch(pattern, urlsplit(url).path)]
            if not selected:
                if source_id == "arab-times":
                    # The dated e-paper routes and site search remain available
                    # before the publisher creates a new monthly partition.
                    continue
                raise ValueError(f"Missing {source_id} archive partition for {month}")
            maps.extend(selected)
        month = (month + timedelta(days=32)).replace(day=1)
    return maps


def kt_search(client, base, terms, recent):
    # Kuwait Times search covers mentions in the text as well as headlines.
    # Monthly sitemap IDs bound pagination in the reverse-chronological results.
    for term in terms:
        page, seen = 1, set()
        while True:
            url = base + "/search/?" + urlencode({"query": term, "page": page})
            doc = parse_html(client.retrieve(url))
            links = doc.xpath('//a[contains(concat(" ",normalize-space(@class)," ")," articleTitle ")]/@href')
            ids = {}
            for href in links:
                link = canonical(base, href, client.hosts)
                match = re.match(r"/article/(\d+)/", urlsplit(link).path)
                if match:
                    ids[int(match[1])] = link
            if ids and not set(ids) - seen:
                raise ValueError("Kuwait Times repeated a search page")
            seen.update(ids)
            yield from (link for i, link in ids.items() if i >= recent)
            next_page = doc.xpath('//*[contains(@class,"pagination")]//a/@href')
            if not ids or max(ids) < recent or not any(re.search(rf"[?&]page={page+1}(?:&|$)", s) for s in next_page):
                break
            page += 1


def discover(client, spec, start, end):
    base = "https://" + urlsplit(spec["sitemap"]).netloc
    index = sitemap(client, spec["sitemap"], "sitemapindex")
    urls, recent, issues = set(), [], set()
    for url in month_maps(index, spec["id"], start, end):
        for entry in sitemap(client, url, "urlset"):
            raw = entry.findtext("{*}loc") or ""
            link = canonical(base, raw, client.hosts)
            if not link:
                continue
            modified = timestamp(entry.findtext("{*}lastmod") or "", None)
            if modified and modified[0] < start:
                continue
            if spec["id"] == "arab-times":
                if arab_times.ISSUE.fullmatch(urlsplit(link).path):
                    issues.add(link)
                    continue
                recent.append(link)
            if spec["id"] == "kuwait-times":
                match = re.match(r"/article/(\d+)/", urlsplit(link).path)
                if not match:
                    continue
                recent.append(int(match[1]))
            # Slugs and publisher-supplied image captions are cheap discovery signals.
            label = unquote(link) + " " + " ".join(entry.xpath('.//*[local-name()="caption" or local-name()="title"]/text()'))
            if any(term.casefold() in label.casefold() for term in spec["hints"]):
                urls.add(link)
    if spec["id"] == "arab-times":
        urls.update(arab_times.issue_links(base, start, end, issues))
        urls.update(arab_times.search_links(client, base, spec["search_terms"], start, set(recent)))
    elif recent and spec.get("search_terms"):
        urls.update(kt_search(client, base, spec["search_terms"], min(recent)))
    return sorted(quote(url, safe=":/?&=%#~!$'()*+,;@") for url in urls)


def direct_page(client, source_id, url):
    doc = parse_html(client.retrieve(url))
    meta = article_meta(doc, url, client.hosts)
    title = doc.xpath('string((//h1)[1])').strip() or meta.title
    date = timestamp(meta.date, "Asia/Kuwait" if source_id in ("kuwait-times", "arab-times") else None)
    if not date or date[1] or not title:
        raise ValueError("Publisher article lacks a verified publication time or headline")
    description = doc.xpath('string(//meta[@name="description"]/@content)')
    try:
        record = article_metadata(doc, url, source_id)
    except ValueError as error:
        if str(error) != "Access restricted":
            raise
    else:
        description += " " + " ".join(paragraphs(container(doc, source_id), record, title))
    lang = meta.declared or ("ar" if urlsplit(url).path.startswith("/ar/") else "en")
    return dict(url=url, title=title, description=description, language=lang, published=date[0].isoformat())


def search(spec, start, end, pending=None):
    host = urlsplit(spec["sitemap"]).hostname
    client = Client({host}, timeout=125 if spec["id"] == "arab-times" else 22)
    urls = discover(client, spec, start, end) if pending is None else pending
    rows, failures = [], {}
    for url in urls:
        try:
            if spec["id"] == "arab-times" and arab_times.ISSUE.fullmatch(urlsplit(url).path):
                rows.extend(arab_times.issue_articles(client, url, start, end))
            else:
                rows.append(direct_page(client, spec["id"], url))
        except Exception as err:
            failures[url] = str(err)[:160]
    return rows, failures
