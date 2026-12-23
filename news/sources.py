"""Source-specific extraction. Each adapter returns only fields within its registered scope."""
import hashlib
import io
import re
from datetime import datetime, time
from email.utils import parsedate_to_datetime
from fractions import Fraction
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from lxml import etree, html
from PIL import Image
from sectors import GENERAL_BUSINESS, normalise, primary_sector

ROOT = Path(__file__).resolve().parents[1]
COUNTRY_ZONE = {'SA': 'Asia/Riyadh'}
INTERNATIONAL_MARKETS = frozenset({"US", "GB", "CN"})
DOMAINS = {
    'aamal': ('www.aamal.com.qa',), 'boursa-disclosures': ('rss.boursakuwait.com.kw', 'www.boursakuwait.com.kw'),
    'saudi-gastat': ('www.stats.gov.sa', 'stats.gov.sa'),
    'ecb': ('www.ecb.europa.eu',), 'federal-reserve': ('www.federalreserve.gov',),
}


def clean(text):
    return ' '.join((text or '').split())


def parse_html(data):
    return html.fromstring(data, parser=html.HTMLParser(encoding='utf-8', no_network=True))


def country_relevance(markets):
    # A cross-border story involving the core MENA watchlist keeps its full weight.
    if any(code != "GL" and code not in INTERNATIONAL_MARKETS for code in markets):
        return 30
    return 25 if INTERNATIONAL_MARKETS.intersection(markets) else 20


def news_item(source, link, title, issued, country, sector, materiality, *, date_only=False, language='en'):
    dest = urlsplit(link)
    if dest.scheme != 'https' or dest.netloc not in DOMAINS[source['id']] or not clean(title):
        raise ValueError('Invalid article destination or title')
    return dict(id=hashlib.sha256(link.encode()).hexdigest()[:24], source=source['id'],
                publisher=source['publisher'], url=link, title=clean(title), issued=issued.isoformat(),
                dateOnly=date_only, markets=[country], sector=sector, materiality=materiality,
                relevance=country_relevance([country]), evidence=10, language=language)


def exchange(source, channel):
    types = [
        (r'credit facilit|loan agreement', 'Credit financing disclosure'),
        (r'contract|tender', 'Contract disclosure'),
        (r'financial (results|statements)|dividend', 'Results or distribution filing'),
        (r'merger|acquisition', 'Corporate transaction filing'),
    ]
    for item in channel.findall('item'):
        title = item.findtext('title') or ''
        issuer, sep, subject = title.partition(' - ')
        if not sep or not re.fullmatch(r'[A-Z0-9][A-Z0-9 .&-]{0,35}',issuer.strip()):
            continue
        for pattern, label in types:
            if re.search(pattern,subject,re.I):
                sector = primary_sector(issuer) or primary_sector(subject)
                yield news_item(source,item.findtext('link'),f'{label} · {issuer.strip()}',
                                parsedate_to_datetime(item.findtext('pubDate')),'KW',sector,25)
                break


def rate_number(value):
    return float(sum(Fraction(part) for part in value.split('-')))


def fed_decision(client, url):
    doc = parse_html(client.retrieve(url))
    text = ' '.join(clean(p.text_content()) for p in doc.xpath('//p[contains(.,"target range")]'))
    number = r'(\d+(?:-\d+/\d+|/\d+|\.\d+)?)'
    pattern = (r'decided to (raise|lower|maintain) the target range for the federal funds rate'
               r'(?: by ' + number + r' percentage points?)? (?:to|at) ' + number + ' to ' + number + ' percent')
    match = re.search(pattern, text, re.I)
    if not match:
        return None
    action, shift, low, high = match.groups()
    verb = {'raise':'raises', 'lower':'cuts', 'maintain':'holds'}[action.lower()]
    title = 'Federal Reserve ' + verb + ' its policy rate'
    if shift:
        title += ' by ' + format(rate_number(shift)*100, 'g') + ' basis points'
    return title, {'low':rate_number(low), 'high':rate_number(high)}


def official_feed(source, client, doc, oldest):
    channel = doc.find('channel')
    if channel is None:
        raise ValueError('Missing RSS channel')
    if source['id']=='boursa-disclosures':
        yield from exchange(source,channel)
        return
    for item in channel.findall('item'):
        title = clean(item.findtext('title'))
        url = clean(item.findtext('link'))
        if source['id']=='federal-reserve':
            if re.search(r'issues FOMC statement',title,re.I):
                title='Federal Reserve releases its monetary policy decision'
            else:
                continue
        elif '/press/pr/' not in url or title.lower()!='monetary policy decisions':
            continue
        if not item.findtext('pubDate'):
            continue
        issued = parsedate_to_datetime(item.findtext('pubDate'))
        if issued < oldest:
            continue
        country = 'US' if source['id'] == 'federal-reserve' else 'GL'
        row = news_item(source,url,title,issued,country,primary_sector(title),35)
        if source['id'] == 'federal-reserve':
            try:
                decision = fed_decision(client,url)
                if decision:
                    row['title'], row['rate'] = decision
            except (ValueError,OSError):
                pass
        yield row


def day_stamp(value, country):
    date = datetime.strptime(clean(value), '%d-%m-%Y').date()
    # A date-only release can safely enter the first edition after its local day has ended.
    return datetime.combine(date,time(23,59,59),ZoneInfo(COUNTRY_ZONE[country]))


def aamal(source, doc):
    for row in doc.xpath('//tr[.//time]'):
        anchors=row.xpath('.//a[normalize-space(text())]')
        if not anchors:
            continue
        title=clean(anchors[0].text_content())
        amount=re.search(r'(?:exceeding|over|worth(?: over)?)\s+QAR\s+([\d,.]+)\s+(million|billion)',title,re.I)
        if not amount or 'contract' not in title.lower():
            continue
        label=f'Aamal group contract announcement · QAR {amount[1]} {amount[2].lower()} threshold'
        url=urljoin(source['publisher_url'],anchors[0].get('href'))
        date=datetime.fromisoformat(row.xpath('string(.//time/@datetime)').replace('Z','+00:00'))
        yield news_item(source,url,label,date,'QA',primary_sector(title),25)


def licensed_image(source, client, doc, url):
    # A generic social preview, uncredited figure or publisher logo carries no article-photo grant.
    for figure in doc.xpath('//main//figure[.//img and .//figcaption]'):
        caption=clean(figure.xpath('string(.//figcaption)'))
        if not re.fullmatch(r'(?:Photo(?:graph)?(?: credit)?|Image(?: credit)?|Source)\s*:\s*(?:GASTAT|General Authority for Statistics)\.?',caption,re.I):
            continue
        src=urljoin(url,figure.xpath('string(.//img/@src)'))
        if re.search('logo|banner|poster',src,re.I):
            continue
        blob=client.retrieve(src,limit=6_000_000)
        with Image.open(io.BytesIO(blob)) as im:
            if im.format not in ('JPEG','PNG','WEBP') or im.width*im.height>16_000_000:
                continue
            im.verify()
        ext={'JPEG':'jpg','PNG':'png','WEBP':'webp'}[im.format]
        name=hashlib.sha256(blob).hexdigest()+'.'+ext
        path=ROOT/'web/data/media'/name
        path.parent.mkdir(exist_ok=True)
        if not path.exists():
            tmp=path.with_suffix('.tmp')
            tmp.write_bytes(blob)
            tmp.replace(path)
        return {'src':'/news-media/'+name,'credit':caption,'origin':src,'licence':source['evidence'][0]}


def saudi(source, client, doc, oldest):
    for card in doc.xpath('//div[contains(@class,"card h-100")][.//*[contains(@class,"card-date")]]'):
        title=clean(card.xpath('string(.//*[contains(@class,"card-title")])'))
        sector=primary_sector(title)
        date=day_stamp(card.xpath('string(.//*[contains(@class,"card-date")])'),'SA')
        url=card.xpath('string(.//a[contains(@href,"/w/news/")]/@href)')
        if not url or date < oldest or not (sector or GENERAL_BUSINESS.search(normalise(title))):
            continue
        result=news_item(source,url,title,date,'SA',sector,15,date_only=True)
        detail=parse_html(client.retrieve(url))
        paragraphs=detail.xpath('//p[not(ancestor::*[contains(@class,"card")])]')
        text=' '.join(clean(p.text_content()) for p in paragraphs)
        # Publish only a complete, labelled three-value series from the same release.
        match=re.search(r'valid customs clearance licen[cs]es.*?December (20\d\d).*?([0-9,]+)(?: licen[cs]es)? at seaports, ([0-9,]+) at airports, and ([0-9,]+) at land ports',text,re.I)
        if match:
            result['graphic']={'year':match[1],'values':[int(n.replace(',','')) for n in match.groups()[1:]]}
        try:
            photo=licensed_image(source,client,detail,url)
            if photo:
                result['image']=photo
        except (OSError,ValueError,Image.DecompressionBombError):
            pass
        yield result


def extract(source, client, oldest):
    raw=client.retrieve(source['morning_reader']['route'])
    key=source['id']
    if key in ('ecb','federal-reserve','boursa-disclosures'):
        doc=etree.fromstring(raw,parser=etree.XMLParser(resolve_entities=False,load_dtd=False,no_network=True))
        return official_feed(source,client,doc,oldest)
    doc=parse_html(raw)
    if key=='aamal':
        if not doc.xpath('//tr[.//time]'):
            raise ValueError('Missing issuer listing')
        return aamal(source,doc)
    if key=='saudi-gastat':
        if not doc.xpath('//*[contains(@class,"card-date")]'):
            raise ValueError('Missing dated news cards')
        return saudi(source,client,doc,oldest)
    raise ValueError('Unconfigured source')
