"""Prepare employee reader copy and locally cached photos from eligible article pages."""
import hashlib
import io
import json
import os
import re
import tempfile
import unicodedata
import logging
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit

from lxml import etree, html
from PIL import Image, ImageOps, IptcImagePlugin

from article_text import ALLOWED, headline, original_language, language_tag
from listings import canonical, origin_hosts
from sources import DOMAINS, clean, parse_html, ROOT
from transport import Client

DATA = ROOT / "web/data"
PARSER_VERSION = 2
PHOTO_VERSION = 3
CACHE = DATA / "reader.json"
MEDIA = DATA / "reader-media"
CONTAINERS = {
    "kuwait-times": "article-body", "arab-times": "article-details", "al-jarida": "articleContent",
    "khaleej-times": "innermixmatch", "oman-observer": "article-desc", "al-anba": "post_content",
    "argaam": "ck-editor", "aamal": "press-release__content", "saudi-gastat": "lh-lg",
    "albayan": "article-content", "alroya": "post-text-container",
    "carnewschina": "article_detail__content", "independent-uk": "main",
    "cnbc": "ArticleBody-articleBody", "sky-news": "sdc-article-body",
    "guardian": "article-body-view",
    "the-national": "article-full-version", "gulf-news": "story-grid",
    "emarat-al-youm": "b-article-body", "al-seyassah": "article-details",
    "aletihad": "art-text", "al-jazeera": "wysiwyg", "economyplus": "prose", "peninsula-qatar": "con-text",
}
WIRE = re.compile(r"\b(?:Reuters|Getty(?: Images)?|AFP|Associated Press|Shutterstock|Bloomberg|AP Photo|WAM|SPA|KUNA|QNA|News Agencies|EPA(?:-EFE)?|Agence France.Presse)\b|رويترز|وكالة الصحافة الفرنسية|أسوشيتد برس|غيتي|أ\.\s?ف\.\s?ب|العُمانية|العمانية|وكالة أنباء الإمارات|وكالة الأنباء السعودية|وكالة الأنباء الكويتية|فرانس برس|Press Association|Handout|Shutterstock|iStock", re.I)
WIDGET = re.compile(r"related|recommended|newsletter|advertis|share-button|read-also|read-more|article-tags|social-share|story-card|copyright-footer|^middle_|author-bio|whatsapp|related-articles", re.I)
WALL = re.compile(r'subscribe to (?:continue|unlock|read (?:this|the full))|اشترك (?:الآن )?(?:لمتابعة القراءة|لقراءة المقال كاملا)', re.I)


def identity(url):
    loc = urlsplit(url)
    query = sorted((k, v) for k, v in parse_qsl(loc.query, keep_blank_values=True)
                   if not k.startswith("utm_") and k not in ("traffic_source", "fbclid", "gclid"))
    return loc.netloc.lower().removeprefix("www."), unquote(loc.path).rstrip("/"), query


def class_nodes(doc, token):
    return doc.xpath('//*[contains(concat(" ",normalize-space(@class)," "),$token) or @id=$name]',
                     token=" " + token + " ", name=token)


def article_metadata(doc, url, source_id):
    canonical = doc.xpath('//link[@rel="canonical"]/@href')
    if source_id == "saudi-gastat" and re.fullmatch(r"/en/w/news/\d+", urlsplit(url).path):
        translated = [url.replace("/en/w/news/", "/ar/w/news/")]
        if canonical == translated:
            canonical = []
    if canonical and any(identity(urljoin(url, v)) != identity(url) for v in canonical):
        raise ValueError("Article identity mismatch")
    records = []
    image_records = {}
    for script in doc.xpath('//script[@type="application/ld+json"]/text()'):
        try:
            data = json.loads(script)
        except (ValueError, RecursionError):
            continue
        pending = list(data) if isinstance(data, list) else [data]
        while pending:
            node = pending.pop()
            if not isinstance(node, dict):
                continue
            if isinstance(node.get("@graph"), list):
                pending.extend(node["@graph"])
            kind = node.get("@type", "")
            types = kind if isinstance(kind, list) else [kind]
            if "ImageObject" in types and isinstance(node.get("@id"), str):
                image_records[urljoin(url, node["@id"])] = node
            if not any(str(t).endswith(("Article", "BlogPosting")) for t in types):
                continue
            link = node.get("url") or node.get("mainEntityOfPage")
            if isinstance(link, dict):
                link = link.get("@id")
            if not link or (isinstance(link, str) and identity(urljoin(url, link)) == identity(url)):
                records.append(node)
    parts = [part for node in records for part in (
        node.get("hasPart") if isinstance(node.get("hasPart"), list) else [node.get("hasPart")]
    ) if isinstance(part, dict)]
    restricted = any(str(n.get("isAccessibleForFree", "")).lower() == "false" for n in records + parts)
    if source_id == "gulf-news":
        story = page_data(doc, "static-page").get("qt", {}).get("data", {}).get("story", {})
        restricted |= str(story.get("access") or "").lower() in ("subscription", "paid", "members-only")
    if restricted or doc.xpath('//*[@itemprop="isAccessibleForFree" and translate(@content,"FALSE","false")="false"]'):
        raise ValueError("Access restricted")
    for el in doc.xpath('//*[(self::script and not(@type="application/json")) or self::style or self::template or self::noscript or @hidden or @aria-hidden="true" or contains(translate(@style," ",""),"display:none") or contains(translate(@style," ",""),"visibility:hidden")]'):
        el.drop_tree()
    if WALL.search(clean(" ".join(doc.xpath("//body//text()[not(ancestor::script)]")))) or doc.xpath('//*[contains(@class,"paywall-inline")]'):
        raise ValueError("Access restricted")
    if len(records) != 1:
        return {}
    record = records[0]
    photos = record.get("image", [])
    resolved = []
    for photo in photos if isinstance(photos, list) else [photos]:
        ref = photo.get("@id") if isinstance(photo, dict) else photo
        details = image_records.get(urljoin(url, ref)) if isinstance(ref, str) else None
        resolved.append({**details, **(photo if isinstance(photo, dict) else {})} if details else photo)
    record["image"] = resolved
    return record


def container(doc, source):
    if source == "federal-reserve":
        nodes = doc.xpath('//*[@id="article"]/*[contains(@class,"col-sm-8") and not(contains(@class,"heading"))]')
        if len(nodes) == 1:
            return nodes[0]
    selectors = [CONTAINERS.get(source), "article-body", "article__body", "article-content",
                 "article__content", "entry-content", "story-body", "post-content", "field--name-body"]
    candidates = [doc.xpath('//*[@itemprop="articleBody"]')]
    candidates.extend(class_nodes(doc, name) for name in selectors if name)
    candidates.append(doc.xpath('//article[not(ancestor::article)]'))
    if source == "ecb":
        candidates.append(doc.xpath('//main'))
    for nodes in candidates:
        if len(nodes) == 1:
            return nodes[0]
    return None


def names(value):
    if isinstance(value, list):
        return ", ".join(filter(None, (names(n) for n in value)))
    if isinstance(value, dict):
        value = value.get("name")
    return clean(value)[:240] if isinstance(value, str) else ""


def third_party(label, source):
    owner = clean(source["publisher"] + " " + source["id"]).casefold()
    return any(m.group().casefold() not in owner for m in WIRE.finditer(label))


def paragraphs(node, record, title):
    lines = []
    if node is not None:
        for el in list(node.iterdescendants()):
            if not isinstance(el.tag, str):
                continue
            if el.tag in ("script","style","aside", "nav", "footer", "header", "figure", "form", "button", "iframe", "h1") or WIDGET.search(el.get("class", "")):
                el.drop_tree()
        blocks = "self::p or self::h2 or self::h3 or self::li or self::blockquote or self::div"
        for el in node.xpath(f'.//*[{blocks}]'):
            if el.tag == "div" and (el.xpath('.//div|.//p|.//li|.//h2|.//h3|.//blockquote') or len(clean(el.text_content())) < 50):
                continue
            if el.tag != "div" and el.xpath('.//p|.//li|.//blockquote'):
                continue
            if el.xpath('.//a') and clean(el.text_content()) == clean(" ".join(el.xpath('.//a//text()'))):
                continue
            text = clean(el.text_content())
            if text.startswith(("Stay up to date with the latest news", "Recommended For You")):
                continue
            if text and text != title and (not lines or text != lines[-1]):
                lines.append(text)
    if not lines and isinstance(record.get("articleBody"), str):
        lines = [clean(line) for line in record["articleBody"].splitlines() if clean(line)]
    if not lines or not 120 <= sum(map(len, lines)) <= 150_000:
        return []
    return lines


def photo_candidates(doc, record, row, source):
    """Keep candidates attached to this article and pair each rendition with its own caption."""
    url = row["url"]
    candidates = []
    images = record.get("image", [])
    for img in images if isinstance(images, list) else [images]:
        if isinstance(img, dict):
            address = img.get("contentUrl") or img.get("url")
            if isinstance(address, str):
                candidates.append((address, names(img.get("creditText") or img.get("copyrightHolder") or img.get("creator")), names(img.get("caption"))))
        elif isinstance(img, str):
            candidates.append((img, "", ""))
    og = doc.xpath('//meta[@property="og:image:secure_url" or @property="og:image" or @name="twitter:image"]/@content')
    candidates.extend((address, "", "") for address in og if address)
    if source["id"] == "albayan" and candidates:
        data = page_data(doc, "__NEXT_DATA__")
        articles = data.get("props", {}).get("pageProps", {}).get("articleData", {}).get("articles", [])
        if articles and isinstance(articles[0].get("image_path"), dict):
            im = articles[0]["image_path"]
            if asset_key(im.get("image_path", "")) == asset_key(candidates[0][0]):
                candidates.insert(0, (candidates[0][0], clean(im.get("image_credit_line")), clean(im.get("image_caption"))))
    if source["id"] == "gulf-news" and candidates:
        story = page_data(doc, "static-page").get("qt", {}).get("data", {}).get("story", {})
        if asset_key(story.get("hero-image-s3-key") or "") == asset_key(candidates[0][0]):
            candidates.insert(0, (candidates[0][0], clean(story.get("hero-image-attribution")), clean(story.get("hero-image-caption"))))

    lead_keys = {asset_key(address) for address, _, _ in candidates}
    body_node = container(doc, source["id"])
    visible = []
    for image in doc.xpath('//img[not(ancestor::nav or ancestor::aside or ancestor::footer)]'):
        trail = list(image.iterancestors())
        if any(WIDGET.search(el.get("class", "")) for el in trail):
            continue
        srcset = image.get("data-srcset") or image.get("srcset") or ""
        addresses = [image.get("data-src"), image.get("data-lazy-src"), image.get("src")]
        addresses.extend(v.strip().split()[0] for v in srcset.split(",") if v.strip())
        addresses = [a for a in addresses if a and not a.startswith(("data:", "blob:"))]
        matched = [a for a in addresses if asset_key(a) in lead_keys]
        in_article = body_node is not None and body_node in trail
        if not matched and not (in_article and (any(el.tag in ("figure", "picture") for el in trail) or not candidates)):
            continue
        caption = clean(image.get("alt"))
        explicit = ""
        for parent in trail[:5]:
            if len(parent.xpath('.//img')) > 2:
                break
            labels = parent.xpath('.//figcaption|.//*[contains(@class,"caption")]')
            credits = parent.xpath('.//*[@itemprop="creditText" or contains(@class,"photo-credit") or contains(@class,"image-credit")]')
            if credits and not explicit:
                explicit = clean(credits[0].text_content())
            if labels:
                caption = clean(labels[0].text_content()).split("Show caption:")[0].strip() or caption
                break
        entry = [(a, explicit, caption) for a in dict.fromkeys(matched or addresses)]
        if matched:
            visible.extend(entry)
        else:
            candidates.extend(entry)
    return [(urljoin(url, a), c, t) for a, c, t in visible + candidates]


def caption_credit(caption, source, aliases):
    for person in source["morning_reader"]["content"].get("photographer_credits", {}):
        if re.search(r"(?:تصوير|photograph(?:y)? by|photo(?:s)? by)\s*[:：]?\s*" + re.escape(person), caption, re.I):
            return person + " / " + source["publisher"]
    # Several newspapers append the photographer or agency to a descriptive sentence.
    bracket = re.search(r"[\[(]([^][()]{2,140})[\])]\.?$", caption)
    if bracket and (WIRE.search(bracket[1]) or "/" in bracket[1]):
        return bracket[1]
    last = re.split(r"[.!?]\s+|\s+\|\s+", caption)[-1].strip().rstrip(".")
    if len(last) <= 100 and last and (WIRE.search(last) or any(a.casefold() in last.casefold() for a in aliases)):
        return last
    match = re.search(r"(?:photo(?:graph)?s?\s+by\s+|(?:photo(?:graph)?s?(?: credit)?|image credit|تصوير)\s*[:：]\s*)(.{2,180})$", caption, re.I)
    return match[1] if match else ""


def lead_photo(doc, record, row, source, client, issues, *, media=None, route="/news-media/"):
    media = MEDIA if media is None else media
    policy = source["morning_reader"]["content"]
    scope = policy.get("photo_scope", "publisher_owned")
    aliases = [source["publisher"], *policy.get("photo_credits", [])]
    candidates = photo_candidates(doc, record, row, source)
    if not candidates:
        issues.add("no_article_image")
        return
    # Agency/photographer credits on visible captions apply to social and schema
    # renditions of the same asset even when those renditions omit the credit.
    metadata = defaultdict(list)
    for address, credit, caption in candidates:
        metadata[asset_key(address)].append((credit or caption_credit(caption, source, aliases), caption))
    def rendition_size(address):
        parsed = urlsplit(address)
        for key, value in parse_qsl(parsed.query):
            if key in ("w", "width") and re.fullmatch(r"\d{1,5}", value):
                return abs(1440 - int(value))
        thumbnail = re.search(r"/(\d{2,4})x\d{2,4}/", parsed.path)
        return abs(1440 - int(thumbnail[1])) if thumbnail else 0

    # Preserve lead-image order but prefer a display-sized version over its mobile thumbnail.
    addresses = defaultdict(list)
    for address, _, _ in candidates:
        addresses[asset_key(address)].append(address)
    ordered = [a for versions in addresses.values() for a in sorted(dict.fromkeys(versions), key=rendition_size)]
    inspected = set()
    for address in ordered:
        host = urlsplit(address).netloc
        if host not in client.hosts:
            issues.add("unregistered_image_host:" + host[:120])
            continue
        if re.search(r"logo|placeholder|default|banner|favicon|poster|/avatars?/", urlsplit(address).path, re.I):
            issues.add("site_artwork")
            continue
        info = metadata[asset_key(address)]
        credits = list(dict.fromkeys(c for c, _ in info if c))
        caption = next((t for _, t in info if t), "")
        external = any(third_party(c + " " + t, source) or re.search(
            r"\bsupplied\b|\bcourtesy of\b|من المصدر", c + " " + t, re.I
        ) for c, t in info)
        if external and scope != "article_photos":
            issues.add("third_party_credit")
            continue
        inspected.add(address)
        if len(inspected) > 4:
            break
        try:
            data = client.retrieve(address, limit=6_000_000, article_image=True)
            with Image.open(io.BytesIO(data)) as im:
                if im.format not in ("JPEG", "PNG", "WEBP", "AVIF") or im.width * im.height > 16_000_000 or min(im.size) < 160:
                    issues.add("unsupported_or_small_image")
                    continue
                iptc = IptcImagePlugin.getiptcinfo(im) or {}
                embedded = [iptc.get((2, 110)), iptc.get((2, 116)), im.getexif().get(33432)]
                credits.extend(clean(s.decode("utf-8", "replace") if isinstance(s, bytes) else s) for s in embedded if isinstance(s, (str, bytes)))
                external |= any(third_party(c, source) for c in credits)
                owner = next((c for c in credits if any(a.casefold() in c.casefold() for a in aliases)), "")
                if scope != "article_photos" and (external or not owner):
                    issues.add("third_party_credit" if external else "ownership_unconfirmed")
                    continue
                credit = next((c for c in credits if third_party(c, source)), "") or owner or next((c for c in credits if c), "")
                out = io.BytesIO()
                raster = ImageOps.exif_transpose(im).convert("RGB")
                raster.thumbnail((1440, 1440))
                raster.save(out, "JPEG", quality=85)
        except (ValueError, OSError, Image.DecompressionBombError) as exc:
            issues.add("image_fetch_or_decode:" + str(exc)[:120])
            continue
        content = out.getvalue()
        name = hashlib.sha256(content).hexdigest() + ".jpg"
        media.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=media, delete=False) as temp:
            temp.write(content)
        os.replace(temp.name, media / name)
        return dict(src=route + name, origin=address, credit=credit[:600], width=raster.width, height=raster.height,
                    alt=clean(caption)[:400], licence=policy.get("photo_basis", policy["basis"]))


def asset_key(url):
    return Path(unquote(urlsplit(url).path)).stem.casefold()


def page_data(doc, identifier):
    raw = doc.xpath('string(//script[@id=$id and @type="application/json"])', id=identifier)
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (ValueError, RecursionError):
        return {}


def wam_article(row, source, client):
    # The WAM public website loads its story from this endpoint after rendering the shell.
    slug = urlsplit(row["url"]).path.rstrip("/").split("/")[-1]
    endpoint = source["morning_reader"]["article_api"]
    item = json.loads(client.retrieve(endpoint + "?" + urlencode({"slug": slug})))
    if (not item.get("shortCode") or slug.split("-")[0] != item["shortCode"] or
            clean(item.get("title")).casefold() != clean(row["title"]).casefold() or item.get("redirectUrl")):
        raise ValueError("Article identity mismatch")
    root = html.Element("html")
    main = html.Element("article")
    root.append(main)
    raw = item.get("body")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("No published WAM article body")
    main.append(html.fragment_fromstring(raw, create_parent="div"))
    # Asset codes associate an image with the article. Photo reuse still requires a credit.
    assets = item.get("articleAsset") or {}
    images = []
    ordered = sorted(assets.get("images") or [], key=lambda im: im.get("code") != assets.get("coverMediaCode"))
    for image in ordered:
        path = image.get("path") or ""
        if not re.fullmatch(r"[A-Za-z0-9_-]+\.(?:jpe?g|png|webp)", path, re.I):
            continue
        # WAM's article template uses the display rendition ("d") of an original ("o").
        display = re.sub(r"o(?=\.[^.]+$)", "d", path)
        for rendition in dict.fromkeys((display, path)):
            images.append({"url": "https://assets.wam.ae/resource/" + rendition,
                           "creditText": image.get("credit") or image.get("copyrightHolder"),
                           "caption": image.get("description")})
    record = article_metadata(root, row["url"], "wam")
    if not re.search(r"\(WAM\)|/\s*وام\s*/|\(وام\)", clean(main.text_content())[:210], re.I):
        raise ValueError("WAM authorship unconfirmed")
    record.update(author=source["publisher"], image=images)
    return root, record


def full_text_items(source, client, feeds=None):
    if feeds is None:
        route = source["morning_reader"]["route"]
        feeds = [(route, client.retrieve(route))]
    items = {}
    for route, raw in feeds:
        root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True))
        for item in root.findall("./channel/item"):
            url = canonical(route, item.findtext("link"), client.hosts)
            if url and item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded"):
                items.setdefault(url, item)
    return items


def rss_document(row, source, item):
    if identity(item.findtext("link") or "") != identity(row["url"]) or headline(item.findtext("title") or "") != headline(row["title"]):
        raise ValueError("RSS article identity mismatch")
    raw = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
    if not raw or not raw.strip():
        raise ValueError("RSS item has no full text")
    article = html.fragment_fromstring(raw, create_parent="article")
    if not len(article):
        lines = (article.text or "").splitlines()
        article.text = None
        for line in lines:
            if clean(line):
                etree.SubElement(article, "p").text = clean(line)
    if re.search(r"(?:\.\.\.|…|اقرأ المزيد|read more)\s*$", article.text_content(), re.I):
        raise ValueError("RSS item contains a teaser")
    doc = html.document_fromstring("<html><body></body></html>")
    doc.find("body").append(article)
    record = article_metadata(doc, row["url"], source["id"])
    record["author"] = item.findtext("{http://purl.org/dc/elements/1.1/}creator") or ""
    return doc, record


def zawya_press_release(url):
    path = unicodedata.normalize("NFC", unquote(urlsplit(url).path))
    return path.startswith(("/en/press-release/", "/ar/بيانا-صحفية/", "/ar/بيانات-صحفية/"))


def editorial_copy(source_id, lines):
    """Remove publisher widgets from extracted copy, including earlier cached versions."""
    if source_id == "bbc":
        kept = []
        for line in lines:
            if line in ("Related topics", "More on this story", "Get in touch"):
                break
            if re.match(r"^Published\s*\d", line):
                # BBC promotion cards pair a linked title with its own timestamp.
                if kept and (kept[-1].startswith("By") or not kept[-1].endswith((".", "!", "”"))):
                    kept.pop()
                continue
            if not line.startswith(("Sign up for our ", "Follow BBC News ")):
                kept.append(line)
        return kept
    if source_id == "carnewschina":
        for i, line in enumerate(lines):
            if line.startswith(("Trusted by industry professionals for ", "Most important news in your inbox")):
                return lines[:i]
    if source_id == "independent-uk":
        return [p for p in lines if not p.startswith(("Want to bookmark your favourite articles", "Already a member? Log in"))]
    if source_id == "cnbc":
        for i, line in enumerate(lines):
            if line.startswith(("Sign up now for the CNBC Investing Club", "Questions for Cramer? Call Cramer:")):
                return lines[:i]
    return lines


def extract_body(doc, record, row, source):
    author = names(record.get("author")) or names(doc.xpath('//meta[@name="author"]/@content'))
    node = container(doc, source["id"])
    if node is not None and source["id"] == "bbc" and node.xpath('.//*[@data-testid="rich-text"]//p'):
        # Linked stories, captions and timestamps sit inside the same article wrapper.
        nodes = node.xpath('.//*[@data-testid="rich-text"]//p | .//*[@data-component="subheadline-block"]//h2')
        body = [clean(p.text_content()) for p in nodes if clean(p.text_content())]
    elif node is not None and source["id"] == "gulf-news":
        sections = node.xpath('.//*[contains(concat(" ",@class," ")," story-element-text ")]')
        body = [clean(p.text_content()) for sec in sections for p in sec.xpath(".//p") if clean(p.text_content())]
    else:
        if node is not None and source["id"] in ("carnewschina", "independent-uk", "cnbc"):
            for widget in node.xpath('./div[starts-with(@id,"mos-") or contains(@class,"b-preferred-source")'
                                     ' or contains(@class,"article_detail__top_stories") or contains(@class,"nwsl-adv")'
                                     ' or contains(@class,"detail__comments")] | .//div[contains(@class,"InlineImage-imageEmbed")]'):
                widget.drop_tree()
        body = paragraphs(node, record, row["title"])
    body = editorial_copy(source["id"], body)
    if sum(map(len, body)) < 120:
        body = []
    if source["id"] == "khaleej-times" and author and body and body[-1].startswith(author + " is "):
        body.pop()
    bylines = doc.xpath('//*[@rel="author" or contains(@class,"byline")]//text()')
    provenance = " ".join([author, *bylines])
    if source["id"] == "alroya":
        provenance = provenance.replace("جريدة الرؤية العمانية", "")
    if body:
        dateline = re.match(r"^.{0,55}?(?:\(([^)]{2,35})\)|[–—-]\s*([^:–—]{2,30}):)", body[0])
        if dateline:
            provenance += " " + (dateline[1] or dateline[2])
    # Distribution services identify externally supplied releases by route or byline.
    syndicated = source["id"] == "zawya" and zawya_press_release(row["url"])
    if source["id"] == "menafn-mena" and author.casefold() != "menafn":
        syndicated = True
    if syndicated or third_party(provenance, source):
        return None, author
    return body, author


def read_story(row, source, client, saved=None, feed_item=None):
    policy = source["morning_reader"]["content"]
    result = {"source": source["id"], "url": row["url"], "policy": policy, "parser": PARSER_VERSION, "photoVersion": PHOTO_VERSION}
    try:
        if source["id"] == "wam":
            doc, record = wam_article(row, source, client)
        else:
            try:
                raw = client.retrieve(row["url"])
            except OSError as exc:
                code = exc.code if isinstance(exc, HTTPError) else None
                if (code is not None and code not in (403, 404, 408, 410, 429) and not 500 <= code < 600
                        or feed_item is None or not policy.get("body")):
                    raise
                doc, record = rss_document(row, source, feed_item)
                result.update(bodyOrigin="publisher_rss", pageStatus=code or "network_error")
            else:
                doc = parse_html(raw)
                record = article_metadata(doc, row["url"], source["id"])
        declared = language_tag(record.get("inLanguage") or doc.xpath("string(//article[@lang][1]/@lang)") or doc.get("lang"))
        if declared and declared not in ALLOWED:
            return {**result, "status": "unsupported_language"}
        if policy.get("body") and saved and saved.get("paragraphs"):
            result.update(paragraphs=saved["paragraphs"], author=saved.get("author", ""))
            if saved.get("bodyOrigin"):
                result["bodyOrigin"] = saved["bodyOrigin"]
        elif policy.get("body"):
            body, author = extract_body(doc, record, row, source)
            if body == [] and feed_item is not None and not result.get("bodyOrigin"):
                # A publisher template can return HTTP 200 with a photo but no article paragraphs.
                # Keep the original page for image selection and only consult the verified feed for text.
                try:
                    feed_doc, feed_record = rss_document(row, source, feed_item)
                    body, author = extract_body(feed_doc, feed_record, row, source)
                except (ValueError, etree.ParserError) as exc:
                    result["feedIssue"] = str(exc)[:200]
                if body:
                    result["bodyOrigin"] = "publisher_rss"
            if body:
                result.update(paragraphs=body, author=author)
        body = result.get("paragraphs")
        if body and not original_language(" ".join(body)[:2000], declared):
            return {**{k:v for k,v in result.items() if k not in ("paragraphs", "author")}, "status": "unsupported_language"}
        if policy.get("photo"):
            issues = set()
            try:
                image = lead_photo(doc, record, row, source, client, issues)
                if image:
                    result["image"] = image
            except (ValueError, OSError, Image.DecompressionBombError) as exc:
                issues.add("image_metadata:" + str(exc)[:120])
            if not result.get("image"):
                result["photoIssues"] = sorted(issues)
        result["status"] = "read" if result.get("paragraphs") or result.get("image") else "no_eligible_content"
    except Exception as exc:
        result["status"] = str(exc)[:200]
    return result


def save(rows):
    with tempfile.NamedTemporaryFile("w", dir=DATA, delete=False) as tmp:
        json.dump(rows, tmp, ensure_ascii=False, separators=(",", ":"))
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, CACHE)


def enrich(state, sources, now, retry=False, *, full_text_feeds=None):
    by_source = {}
    for source in sources:
        reader = source["morning_reader"]
        content = dict(reader.get("content", {}))
        permissions = source.get("permissions", {})
        for field, required in (("body", ("collect_article", "store_body", "display_body")),
                                ("photo", ("collect_article", "fetch_photo", "cache_photo", "display_photo"))):
            content[field] = bool(content.get(field)) and all(
                permissions.get(k) in ("documented", "owner_reported") for k in required
            )
        by_source[source["id"]] = {**source, "morning_reader": {**reader, "content": content}}
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    allowed = {}
    groups = defaultdict(list)
    leads = {key for edition in state["editions"] for key in edition.get("lead", [])}
    for edition in reversed(state["editions"]):
        for key in dict.fromkeys(edition["today"] + edition["archive"]):
            if key in allowed:
                continue
            row = state["items"].get(key)
            source = by_source.get(row["source"]) if row else None
            reader = source.get("morning_reader", {}) if source else {}
            policy = reader.get("content", {})
            if not (policy.get("body") or policy.get("photo")):
                continue
            expires = datetime.fromisoformat(row["issued"]) + timedelta(days=reader["cache_days"])
            if now >= expires or (source.get("grant_expires_on") or "9999") < now.date().isoformat():
                continue
            old = cache.get(key, {})
            same_article = old.get("parser") == PARSER_VERSION and old.get("url") == row["url"] and old.get("source") == row["source"]
            same_policy = same_article and old.get("policy") == policy
            previous = old if same_policy else {}
            if previous.get("paragraphs"):
                cleaned = editorial_copy(source["id"], previous["paragraphs"])
                if cleaned != previous["paragraphs"]:
                    previous = {**previous, "paragraphs": cleaned} if sum(map(len, cleaned)) >= 120 else {}
            if same_article and not same_policy:
                # A new photo grant does not invalidate an independently authorised cached body.
                old_policy = old.get("policy", {})
                if policy.get("body") and old_policy.get("body") and policy.get("basis") == old_policy.get("basis") and old.get("paragraphs"):
                    previous = dict(source=row["source"], url=row["url"], parser=PARSER_VERSION,
                                    policy=policy, paragraphs=old["paragraphs"], author=old.get("author", ""))
            if previous.get("paragraphs") and not original_language(" ".join(previous["paragraphs"])[:2000]):
                previous = {**{k:v for k,v in previous.items() if k not in ("paragraphs", "author", "image")},
                            "status": "unsupported_language"}
            allowed[key] = previous
            if previous.get("status") == "unsupported_language":
                continue
            photo = previous.get("image")
            missing_file = photo and not (MEDIA / Path(photo["src"]).name).is_file()
            refresh_photo = retry and (not photo or (key in leads and photo.get("width", 0) < 800))
            needs_photo = policy.get("photo") and (previous.get("photoVersion") != PHOTO_VERSION or missing_file or refresh_photo)
            check_feed = (row["source"] in (full_text_feeds or {})
                          or (reader.get("full_text_rss") and not previous.get("feedChecked")))
            missing_feed = check_feed and policy.get("body") and not previous.get("paragraphs")
            if needs_photo or missing_feed or not previous.get("status") or (retry and policy.get("body") and not previous.get("paragraphs")):
                groups[source["id"]].append(row)
    if allowed != cache:
        save(allowed)

    def read_source(pair):
        sid, rows = pair
        source = by_source[sid]
        media_hosts = set(source["morning_reader"]["content"].get("asset_hosts", [])) | set(source["morning_reader"].get("asset_hosts", []))
        hosts = origin_hosts(source) | set(DOMAINS.get(sid, ())) | media_hosts
        client = Client(hosts, timeout=22, media_hosts=media_hosts)
        feed = None
        captured = (full_text_feeds or {}).get(sid)
        if (captured or source["morning_reader"].get("full_text_rss")) and source["morning_reader"]["content"].get("body"):
            try:
                feed = full_text_items(source, client, captured)
            except (OSError, ValueError, etree.XMLSyntaxError) as exc:
                logging.warning("Full-text feed unavailable for %s: %s", sid, exc)
        updated = {}
        for row in rows:
            key = row["id"]
            previous = allowed[key]
            if retry:
                failures = [previous.get("status", ""), *previous.get("photoIssues", [])]
                client.timeout = 90 if any("curl: (28)" in message for message in failures) else 35
            item = feed.get(row["url"]) if feed is not None else None
            updated[key] = read_story(row, source, client, previous, feed_item=item)
            if feed is not None:
                updated[key]["feedChecked"] = True
            # The publisher can rotate a public RSS item out while its local copy is still in retention.
            if previous.get("bodyOrigin") == "publisher_rss" and previous.get("paragraphs") and updated[key]["status"].startswith(("HTTP Error 403:", "HTTP Error 404:", "HTTP Error 410:")):
                updated[key] = previous
        return updated
    with ThreadPoolExecutor(max_workers=12) as pool:
        pending = [pool.submit(read_source, group) for group in groups.items()]
        for task in as_completed(pending):
            updated = task.result()
            for key, entry in updated.items():
                old = allowed[key]
                transient = entry.get("status", "").startswith(("curl:", "HTTP Error 5", "HTTP Error 429"))
                if transient:
                    for field in ("paragraphs", "author", "image", "bodyOrigin"):
                        if field in old:
                            entry[field] = old[field]
                if old.get("image") and not entry.get("image") and any("curl:" in issue or "HTTP Error 5" in issue for issue in entry.get("photoIssues", [])):
                    entry["image"] = old["image"]
                allowed[key] = entry
            save(allowed)
            print(f"Reader: {next(iter(updated.values()))['source']}, {len(updated)} checked", flush=True)
    used = {Path(v["image"]["src"]).name for v in allowed.values() if v.get("image")}
    for path in MEDIA.glob("*.jpg"):
        if path.name not in used:
            path.unlink()
    print(f"Reader cache: {sum(bool(v.get('paragraphs')) for v in allowed.values())} bodies, "
          f"{sum(bool(v.get('image')) for v in allowed.values())} photos", flush=True)
