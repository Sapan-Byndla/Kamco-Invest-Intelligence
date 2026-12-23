"""Discover Arab Times Kuwait's web stories and independently paged e-paper articles."""
import base64
from collections import Counter
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit

from listings import article_meta, canonical, timestamp
from reader import article_metadata
from sources import parse_html

HOST = "www.arabtimesonline.com"
ISSUE = re.compile(r"/news/(\d{1,2}(?:st|nd|rd|th)-[a-z]{3})-(?:\d{4}-arab-times-(?:kuwait-)?epaper|\d{5,})/?$", re.I)
PDF = re.compile(r"/arabtimes/uploads/images/\d{4}/\d{2}/\d{2}/\d+\.pdf$")


def is_paper(url):
    parsed = urlsplit(url)
    return (parsed.scheme == "https" and parsed.netloc == HOST and bool(PDF.fullmatch(parsed.path))
            and bool(re.fullmatch(r"page=[1-9]\d?(?:&search=[\w%.-]+)?", parsed.fragment)))


def search_links(client, base, terms, start, recent):
    # The publisher search widget includes matches in the copy, but its cards
    # lack publication times. Image dates only narrow the search outside the
    # active sitemap. The article's actual date is always checked downstream.
    for term in terms:
        url = base + "/search/?" + urlencode({"query": term, "page": 1})
        doc = parse_html(client.retrieve(url))
        for card in doc.xpath('//*[contains(@class,"at-search-widget")]//div[contains(@class,"article col-")]'):
            href = card.xpath('string(.//h2[contains(@class,"article-title")]/a/@href)')
            link = canonical(base, href, client.hosts)
            if not link or not urlsplit(link).path.startswith("/news/"):
                continue
            photo = card.xpath('string(.//img[1]/@src)')
            stamp = re.search(r"/uploads/images/(\d{4}/\d{2}/\d{2})/", photo)
            if link in recent or not stamp or stamp[1] >= (start - timedelta(days=1)).strftime("%Y/%m/%d"):
                yield link


def issue_links(base, start, end, indexed):
    # A monthly sitemap can end mid-month. Fill gaps using the publisher's two
    # dated issue formats. Friday's issue covers Saturday too. Issues are
    # generally uploaded in Kuwait the evening before the printed date.
    yield from indexed
    days = {ISSUE.fullmatch(urlsplit(url).path)[1].lower() for url in indexed}
    day = (start + timedelta(microseconds=1)).date()
    while day <= end.date():
        n = day.day
        suffix = "th" if 11 <= n <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        slug = f"{n}{suffix}-{day:%b}".lower()
        if day.weekday() != 5 and slug not in days:
            yield f"{base}/news/{slug}-{day.year}-arab-times-kuwait-epaper/"
        day += timedelta(days=1)


def read_pdf(client, url):
    if urlsplit(url).netloc != HOST or not PDF.fullmatch(urlsplit(url).path):
        raise ValueError("Unrecognized Arab Times issue URL")
    raw = client.retrieve(url, limit=48_000_000)
    # The reports worker also uses PDFium. Keep each untrusted issue in a
    # short-lived process so the two parsers never share native state.
    job = subprocess.run([sys.executable, str(Path(__file__).with_name("arab_times_pdf.py"))],
                         input=raw, capture_output=True, timeout=45)
    if job.returncode:
        raise ValueError("Arab Times e-paper parsing failed")
    articles = json.loads(job.stdout)
    counts = Counter(item["page"] for item in articles)
    by_url = {}
    for item in articles:
        link = url + "#page=" + str(item["page"])
        if counts[item["page"]] > 1:
            link += "&search=" + quote(item["title"], safe="")
        by_url[link] = item
    return by_url


def issue_articles(client, url, start, end):
    for candidate in dict.fromkeys([url, url.replace("-kuwait-epaper/", "-epaper/")]):
        try:
            doc = parse_html(client.retrieve(candidate))
        except HTTPError as err:
            if err.code == 404:
                continue
            raise
        # An absent issue can redirect to a generic search page with HTTP 200.
        if doc.xpath('//link[@rel="canonical" and contains(@href, "/search")]'):
            continue
        meta = article_meta(doc, candidate, client.hosts)
        article_metadata(doc, candidate, "arab-times")
        published = timestamp(meta.date, "Asia/Kuwait")
        if not published or published[1]:
            raise ValueError("No verified e-paper publication timestamp")
        if not start < published[0] <= end:
            return []
        links = {canonical(candidate, href, client.hosts) for href in
                 doc.xpath('//*[contains(@class,"article-details")]//a[contains(@href,".pdf")]/@href')}
        if len(links) != 1:
            raise ValueError("No unique e-paper PDF")
        items = read_pdf(client, links.pop())
        return [dict(url=link, title=item["title"], language="en", published=published[0].isoformat(),
                     description=" ".join([item["author"], *item["paragraphs"]]), paper=item)
                for link, item in items.items()]
    # The publisher skips public holidays and sometimes has no issue.
    return []


def reader_copy(client, row, available):
    url = row["url"]
    if url not in available:
        available.update(read_pdf(client, url.split("#")[0]))
    item = available.get(url)
    if not item or item["title"] != row["title"]:
        raise ValueError("Newspaper article identity changed")
    return item


def store_photo(item, media, url, policy):
    image = item.get("image")
    if not image or policy.get("photo_scope") != "article_photos":
        return None
    raw = base64.b64decode(image["jpeg"], validate=True)
    name = hashlib.sha256(raw).hexdigest() + ".jpg"
    media.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=media, delete=False) as temp:
        temp.write(raw)
    os.replace(temp.name, media / name)
    return dict(src="/group-media/" + name, origin=url, credit="Arab Times Kuwait",
                width=image["width"], height=image["height"], alt="", licence=policy["photo_basis"])
