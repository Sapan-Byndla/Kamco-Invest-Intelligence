"""Build isolated offline test inputs without using an operator's source policies."""
import json
import tempfile
from pathlib import Path
from unittest.mock import patch


def install(case):
    root = Path(case.enterClassContext(tempfile.TemporaryDirectory()))
    folder = root / "rebuild"
    folder.mkdir()
    publishers = [
        ("arab-times", "Arab Times", "www.arabtimesonline.com"),
        ("kuwait-times", "Kuwait Times", "kuwaittimes.com"),
        ("zawya", "Zawya", "www.zawya.com"),
        ("al-rai", "Al Rai", "www.alraimedia.com"),
    ]
    fields = ("collect_listing", "collect_article", "store_headline", "display_headline",
              "store_body", "display_body", "fetch_photo", "cache_photo", "display_photo")
    # These dummy permissions are valid only inside mocked tests.
    sources = [
        dict(id=key, publisher=name, publisher_url=f"https://{host}/", routes=[],
             enabled=True, permissions=dict.fromkeys(fields, "documented"),
             morning_reader=dict(cache_days=5, content=dict(body=True, photo=True, photo_scope="article_photos", basis="mock", photo_basis="mock")))
        for key, name, host in publishers
    ]
    direct = [
        dict(id=key, name=name, sitemap=f"https://{host}/sitemap.xml",
             hints=["kipco", "kamco"], search_terms=["Kamco"])
        for key, name, host in publishers[:3]
    ]
    group = dict(
        archive_from="2026-11-01", direct_publishers=direct,
        exclude_official_domains_and_subdomains=["burgan.com", "kamcoinvest.com", "kipco.com"],
        entities=[
            dict(id="kipco", aliases=["KIPCO", "شركة مشاريع الكويت"]),
            dict(id="burgan-bank", aliases=["Burgan Bank", "بنك برقان"]),
            dict(id="burgan-capital", aliases=["Burgan Capital", "برقان كابيتال", "برقان كابيتل"]),
            dict(id="kamco-invest", aliases=["Kamco Invest", "كامكو إنفست"]),
        ],
    )
    register = folder / "sources.json"
    register.write_text(json.dumps(dict(sources=sources, group_news=group,
        news_edition=dict(market_closes=dict(enabled=True, public_daily_feeds=[])))))
    history = [dict(issued="2026-11-15", entities=["kipco"], language="en", publisher="Mock",
                    title="KIPCO opens a new office", url="https://publisher.example/office")]
    (folder / "group-history.json").write_text(json.dumps(history))
    for name, value in (("group_news.ROOT", root), ("group_photos.ROOT", root),
                        ("market_closes.REGISTER", register)):
        case.enterClassContext(patch(name, value))
