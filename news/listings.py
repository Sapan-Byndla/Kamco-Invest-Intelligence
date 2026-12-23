"""Extract linked headline metadata from registered feeds and public publisher listings."""
import hashlib
import json
import re
import unicodedata
import time
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from lxml import etree
from sources import INTERNATIONAL_MARKETS, clean, country_relevance, parse_html
from sectors import GENERAL_BUSINESS, normalise, primary_sector
from article_text import headline, language_tag

ZONES = dict(
    KW="Asia/Kuwait",
    SA="Asia/Riyadh",
    AE="Asia/Dubai",
    QA="Asia/Qatar",
    BH="Asia/Bahrain",
    OM="Asia/Muscat",
    EG="Africa/Cairo",
    JO="Asia/Amman",
    MA="Africa/Casablanca",
    US="America/New_York",
    GB="Europe/London",
    CN="Asia/Shanghai",
)
COUNTRIES = {
    "KW": r"kuwait|الكويت|كويتي|kowe[iï]t|\bboursa\b|zaintech|بنك برقان|بنك وربة|\b(?:burgan bank|warba bank)\b",
    "SA": r"saudi|riyadh|tadawul|aramco|السعود|الرياض\b|ارامكو",
    "AE": r"\buae\b|emirat|dubai|abu dhabi|sharjah|\b(?:adx|dfm|dxb|adib)\b|الامارات|دبي|ابو ?ظبي|الشارقة",
    "QA": r"qatar|doha|قطر|الدوحة",
    "BH": r"bahrain|manama|البحرين|المنامة",
    "OM": r"\boman(?:is?)?\b|muscat|سلطنة عمان|عماني|السلطان هيثم|مسقط",
    "EG": r"egypt|égypt|cairo|\b(?:sczone|egx\d*)\b|مصر(?:[يى]ة?)?\b|القاهرة",
    "JO": r"\bjordan(?:ians?)?\b|\bamman\b|الاردن",
    "MA": r"morocc|maroc|casablanca|rabat|المغرب",
    "US": (r"\b(?:united states|usa|america(?:ns?)?|new york(?! times\b)|wall st(?:reet)?|washington(?: d\.?c\.?)?"
           r"|federal reserve|fomc|white house|nyse|nasdaq(?:[- ](?:100|composite))?|s&p 500|dow jones)\b"
           r"(?! (?:dubai|stockholm|nordic|copenhagen|helsinki|baltic))"
           r"|الولايات المتحدة|امريكا(?! (?:اللاتينية|الجنوبية|الشمالية))|امريك[يى]|نيويورك|وول ستريت"
           r"|الاحتياطي (?:الفيدرالي|الفدرالي|الاتحادي)|ناسداك(?! دبي)|داو جونز|واشنطن"),
    "GB": (r"\b(?:u\.?k|united kingdom|britain|british|england|scotland|wales|northern ireland"
           r"|london|ftse (?:100|250)|boe)\b|المملكة المتحدة|بريطانيا|بريطان[يى]|انجلترا|انكلترا|لندن|فوتسي 100"),
    "CN": (r"\b(?:china|chinese|beijing|shanghai|shenzhen|pboc|csi 300)\b"
           r"|\b[وف]?[بكل]?(?:ال|ل)?صين(?:[يى](?:ة|ون|ين|ات)?)?\b|بكين|شنغهاي|شنتشن"),
}
# A currency denomination, especially in Gulf bond and trade coverage, is not
# evidence that the issuer or the investment is in the United States.
US_CURRENCY = re.compile(r"\b(?:u\.?s\.?a?\.?|american)\s*(?:\$|dollars?\b|cents?\b)"
                         r"|دولار(?:ات)?\s+(?:ال)?امريك[يى]ة?", re.I)
US_ABBREVIATION = re.compile(r"\b(?:US|U\.S|Fed(?! up\b)|FED)\b")
AMERICAS = re.compile(r"\b(?:latin|south|north|central) america(?:ns?)?\b")
INDEX = re.compile(r"\b(?:s&p 500|dow jones|nasdaq(?:[- ](?:100|composite))?|ftse (?:100|250)"
                   r"|csi 300|shanghai composite|wall street|stock futures)\b|وول ستريت|ناسداك|فوتسي 100|داو جونز")
POLICY = re.compile(r"\b(?:fed|fomc|boe|pboc)\b.*\b(?:rates?|basis points|loans?|liquidity|lending)\b")
HIGH = r"interest rate decision|rate (?:cut|hike)|merger|acquisition|interest rates?|policy rate|base rate|discount rate|سعر الخصم|tariffs?|الفائدة|اندماج|استحواذ"
MEDIUM = r"contract|earnings|results|profit|billion|acqui|million|investment|investissement|مليار|مليون|أرباح|عقد"
NOISE = r"football|world cup|celebrity|matchday|beauty pageant|كأس العالم|كرة القدم|دوري أبطال|banquet|prize draw|winners of .*draw|cardholders .*% off|شباك التذاكر|يكرّم الفائزين|شخصية العام|how (?:do|to) .*deal with"
AR = re.compile("[\u0600-\u06ff]")
NEWS_TYPE = re.compile(r"Article|NewsArticle|BlogPosting|ReportageNewsArticle|PressRelease")
SKIP_PATH = re.compile(
    r"/(?:author|tag|category|topic|login|account|video|photo-gallery|search|privacy|terms|contact|about)(?:/|$)|\.(?:pdf|png|webp|jpg|mp4|xml)$",
    re.I,
)


def norm(text):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold()))


def origin_hosts(source):
    urls = source["routes"] + [source["publisher_url"]]
    hosts = {urlsplit(u).hostname for u in urls if urlsplit(u).scheme == "https"}
    hosts.update(source.get("morning_reader", {}).get("article_hosts", []))
    return {
        v for h in hosts if h for v in (h, h.removeprefix("www."), "www." + h.removeprefix("www."))
    }


def canonical(base, href, hosts):
    try:
        p = urlsplit(urljoin(base, (href or "").strip()))
        if not href or p.scheme not in ("http", "https") or p.netloc.lower() not in hosts:
            return ""
        query = urlencode(
            [
                (k, v)
                for k, v in parse_qsl(p.query, keep_blank_values=True)
                if not k.lower().startswith("utm_") and k not in ("fbclid", "gclid")
                and not (p.hostname in ("www.bbc.co.uk", "www.bbc.com") and k in ("at_medium", "at_campaign"))
                and not (p.hostname == "www.ft.com" and re.fullmatch(r"syn-[0-9a-f]+", k))
            ]
        )
        return urlunsplit(("https", p.netloc.lower(), p.path, query, ""))
    except ValueError:
        return ""


def timestamp(raw, zone):
    raw = clean(raw)
    if not raw:
        return None
    for parser in (
        lambda x: datetime.fromisoformat(x.replace("Z", "+00:00")),
        parsedate_to_datetime,
    ):
        try:
            dt = parser(raw)
            only = bool(re.fullmatch(r"\d{4}-\d\d-\d\d", raw))
            if dt.tzinfo is None:
                if not zone:
                    return None
                dt = dt.replace(tzinfo=ZoneInfo(zone))
            return dt, only
        except (TypeError, ValueError, OverflowError):
            pass
    return None


@dataclass
class Candidate:
    url: str
    title: str
    date: str
    tags: str = ""
    declared: str = ""


def feed_entries(data, url, hosts):
    root = etree.fromstring(
        data, etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
    )
    if etree.QName(root).localname.lower() not in ("rss", "feed", "rdf"):
        raise ValueError("Expected RSS or Atom")
    for node in root.xpath('//*[local-name()="item" or local-name()="entry"]'):

        def field(name):
            return clean(node.xpath(f'string(./*[local-name()="{name}"][1])'))

        href = node.xpath(
            'string(./*[local-name()="link" and (@rel="alternate" or not(@rel))]/@href)'
        ) or field("link")
        if not href:
            href = field("guid")
        date = field("pubDate") or field("published") or field("date")
        tags = " ".join(
            clean(n.get("term") or n.text) for n in node.xpath('./*[local-name()="category"]')
        )
        yield Candidate(canonical(url, href, hosts), field("title"), date, tags,
                        language_tag(node.get("{http://www.w3.org/XML/1998/namespace}lang") or field("language")))


def objects(value):
    if isinstance(value, dict):
        yield value
        for v in value.values():
            yield from objects(v)
    elif isinstance(value, list):
        for v in value:
            yield from objects(v)


def structured(doc, base, hosts):
    for script in doc.xpath('//script[contains(@type,"ld+json")]'):
        try:
            data = json.loads(script.text or "")
        except (ValueError, RecursionError):
            continue
        for obj in objects(data):
            if not NEWS_TYPE.search(str(obj.get("@type", ""))):
                continue
            url = obj.get("url") or obj.get("mainEntityOfPage") or base
            if isinstance(url, dict):
                url = url.get("@id", "")
            title = obj.get("headline") or obj.get("name")
            if isinstance(url, str) and isinstance(title, str):
                yield Candidate(
                    canonical(base, url, hosts), title, str(obj.get("datePublished") or ""), declared=language_tag(obj.get("inLanguage"))
                )


def article_meta(doc, url, hosts):
    declared = language_tag(doc.xpath("string(//article[@lang][1]/@lang)") or doc.get("lang"))
    for item in structured(doc, url, hosts):
        if item.url.rstrip("/") == url.rstrip("/") and item.date:
            item.declared = item.declared or declared
            return item
    date = doc.xpath(
        'string((//meta[@property="article:published_time" or @itemprop="datePublished" or @name="pubdate" or @name="datePublished"]/@content | //article//time[not(contains(@class,"updated"))]/@datetime)[1])'
    )
    title = doc.xpath("string((//h1)[1])") or doc.xpath(
        'string(//meta[@property="og:title"]/@content)'
    )
    return Candidate(url, clean(title), date, declared=declared)


def list_entries(doc, url, hosts):
    found = {}
    for x in structured(doc, url, hosts):
        if x.url and x.url != url:
            found[x.url] = x
    for a in doc.xpath("//a[@href and not(ancestor::nav or ancestor::footer or ancestor::header)]"):
        link = canonical(url, a.get("href"), hosts)
        if not link or link == url or SKIP_PATH.search(urlsplit(link).path):
            continue
        title = clean(a.get("title") or a.text_content())
        if not 20 <= len(title) <= 320:
            continue
        nodes = a.xpath("ancestor::*[self::article or self::li or self::tr][1]")
        date = ""
        if nodes:
            dates = nodes[0].xpath(".//time/@datetime")
            if len(dates) == 1:
                date = dates[0]
        p = urlsplit(link)
        article_like = (
            a.xpath("ancestor::h2|ancestor::h3|ancestor::h4|.//h2|.//h3|ancestor::article")
            or re.search(r"\d{3,}|(?:[^/]+-){3,}|/news/[^/]+", p.path, re.I)
            or re.search(r"\d{3,}", p.query)
        )
        if not article_like:
            continue
        if link not in found or (date and not found[link].date):
            found[link] = Candidate(link, title, date)
    return list(found.values())


def country_mentions(title):
    # Keep the acronym case-sensitive so a phrase like "tell us" cannot
    # turn a global headline into a US story. Arabic diacritics vary by outlet.
    text = AMERICAS.sub(" ", US_CURRENCY.sub(" ", normalise(title.replace("عُمان", "سلطنة عمان"))))
    if US_ABBREVIATION.search(US_CURRENCY.sub(" ", title)):
        text += " united states"
    return [code for code, pattern in COUNTRIES.items() if re.search(pattern, text)]


def classify(title, tags, source):
    text = title.casefold()
    if re.search(NOISE, text):
        return [], None, 0
    sector = primary_sector(title, tags)
    if not sector and INDEX.search(text):
        sector = "financial-services"
    if not sector and not GENERAL_BUSINESS.search(normalise(title)) and not POLICY.search(text):
        return [], None, 0
    home = source["allocation_market"]
    markets = country_mentions(title)
    if not markets and tags:
        # A publisher's country section can identify an otherwise unlabelled
        # story. Long SEO keyword lists often name unrelated markets.
        sections = country_mentions(tags)
        if len(sections) == 1 and (sections[0] == home or len(tags.split()) <= 4):
            markets = sections
    institution = source["source_type"] in {
        "official",
        "issuer",
        "central_bank",
        "exchange",
        "regulator",
        "statistics",
    }
    local_context = re.search(
        r"\b(?:kwd|sar|aed|qar|omr|egp|jod|dirhams?|riyal|dinars?)\b|ريال|درهم|دينار|السلطان|البنك المركزي|وزير|وزارة|الهيئة|مجلس الوزراء",
        text,
    )
    if not markets and home in ZONES and (
        institution or source.get("domestic_scope") is True
        or (home not in INTERNATIONAL_MARKETS and local_context)
    ):
        markets = [home]
    return (
        markets or ["GL"],
        sector,
        35 if re.search(HIGH, text) else 25 if re.search(MEDIUM, text) else 15,
    )


def news_sitemap(client, base, hosts):
    """Use a publisher-advertised news sitemap; lastmod is never a publication timestamp."""
    rules = client.rules.get(urlsplit(base).netloc)
    if rules is None:
        return []
    links = [canonical(base, u, hosts) for u in rules.site_maps() or []]
    visited = set()
    found = []
    while links and len(visited) < 3:
        links.sort(key=lambda u: ("news" not in u.lower(), len(u)))
        url = links.pop(0)
        if not url or url in visited:
            continue
        visited.add(url)
        try:
            raw = client.retrieve(url)
            doc = etree.fromstring(
                raw, parser=etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
            )
        except (ValueError, OSError, etree.XMLSyntaxError):
            continue
        for node in doc.xpath('//*[local-name()="sitemap"]/*[local-name()="loc"]'):
            if "news" in (node.text or "").lower():
                links.append(canonical(url, node.text, hosts))
        for node in doc.xpath('//*[local-name()="url"][*[local-name()="news"]]'):
            link = canonical(url, node.xpath('string(./*[local-name()="loc"])'), hosts)
            title = node.xpath('string(.//*[local-name()="title"])')
            date = node.xpath('string(.//*[local-name()="publication_date"])')
            if link and title and date:
                found.append(Candidate(link, title, date, declared=language_tag(node.xpath('string(.//*[local-name()="language"])'))))
        if found:
            break
    return found


def generic(source, client, stats, *, full_text_feeds=None):
    url = source["morning_reader"]["route"]
    hosts = client.hosts
    started = time.monotonic()
    raw = client.retrieve(url)
    reader = source["morning_reader"]
    may_keep_feed = (full_text_feeds is not None and reader.get("full_text_rss") is not False
                     and reader.get("content", {}).get("body")
                     and all(source.get("permissions", {}).get(k) in ("owner_reported", "documented")
                             for k in ("collect_article", "store_body", "display_body")))

    def read_feed(payload, route):
        entries = list(feed_entries(payload, route, hosts))
        if may_keep_feed and b"http://purl.org/rss/1.0/modules/content/" in payload:
            full_text_feeds.setdefault(source["id"], []).append((route, payload))
        return entries

    feed = source["route_type"] in ("rss", "atom") or re.search(
        rb"<(?:rss|feed|rdf:RDF)[\s>]", raw[:1600], re.I
    )
    if feed:
        try:
            candidates = read_feed(raw, url)
            stats["method"] = "feed"
        except (ValueError, etree.XMLSyntaxError):
            if b"<html" not in raw[:5000].lower():
                raise
            feed = False
    if feed and len(source["routes"]) > 1:
        for route in source["routes"]:
            if route == url:
                continue
            try:
                candidates.extend(read_feed(client.retrieve(route), route))
            except (ValueError, OSError, etree.XMLSyntaxError) as exc:
                stats.setdefault("route_errors", []).append(str(exc)[:100])
    if not feed:
        doc = parse_html(raw)
        candidates = list_entries(doc, url, hosts)
        stats["method"] = "listing"
        for link in doc.xpath(
            '//link[@rel="alternate" and (contains(@type,"rss") or contains(@type,"atom"))]/@href'
        )[:2]:
            endpoint = canonical(url, link, hosts)
            if not endpoint:
                continue
            try:
                more = list(feed_entries(client.retrieve(endpoint), endpoint, hosts))
                if more:
                    candidates = more + candidates
                    stats["method"] = "listing+feed"
                    break
            except (ValueError, OSError, etree.XMLSyntaxError):
                continue
    if not feed and not any(c.date for c in candidates):
        supplemental = news_sitemap(client, url, hosts)
        if supplemental:
            stats["method"] += "+news-sitemap"
            candidates = supplemental + candidates
    zone = reader.get("timezone") or ZONES.get(source["allocation_market"])
    seen = set()
    details = 0
    for c in candidates:
        if not c.url or not c.title or c.url in seen:
            continue
        seen.add(c.url)
        stats["candidates"] += 1
        dt = timestamp(c.date, zone)
        # GOV.UK Atom lists revisions. Only the release page can establish publication.
        detail_limit = 40 if not feed else (6 if source["id"] == "govuk-dbt" else 0)
        if not dt and details < detail_limit and time.monotonic() - started < 100:
            details += 1
            try:
                item = article_meta(parse_html(client.retrieve(c.url)), c.url, hosts)
                dt = timestamp(item.date, zone)
                if dt and item.title:
                    c.title = item.title
                    c.declared = item.declared or c.declared
            except (OSError, ValueError, etree.ParserError) as exc:
                stats["detail_errors"] += 1
                if "429" in str(exc):
                    break
        if not dt:
            stats["undated"] += 1
            continue
        date, day_only = dt
        title = headline(c.title)
        if source["id"] == "uk-ons" and re.search(r"\b(?:time series|datasets?|supporting tables)\b", title, re.I):
            continue
        markets, sector, materiality = classify(title, c.tags, source)
        yield dict(
            id=hashlib.sha256(c.url.encode()).hexdigest()[:24],
            source=source["id"],
            publisher=source["publisher"],
            url=c.url,
            title=title,
            issued=date.isoformat(),
            dateOnly=day_only,
            markets=markets or ["GL"],
            sector=sector,
            materiality=materiality,
            tags=clean(c.tags)[:400],
            relevance=country_relevance(markets),
            evidence=5,
            declaredLanguage=c.declared,
        )
    stats["detail_requests"] = details
