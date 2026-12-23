import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from reader import editorial_copy, extract_body, read_story
from sources import parse_html


class ReaderTests(unittest.TestCase):
    url = 'https://press.example/news/event'
    row = {'url': url, 'title': 'Market update'}
    source = {'publisher': 'Example Press', 'id': 'example',
              'morning_reader': {'content': {'body': True, 'photo': True, 'basis': 'test'}}}
    copy = 'The company published its original trading update for the period. ' * 3

    def test_international_reader_omits_publisher_widgets(self):
        for source_id, markup in [
            ("bbc", '<article>Published1 hour ago<div data-testid="rich-text"><p>{}</p></div><p>Related topics</p></article>'),
            ("independent-uk", '<div id="main"><div id="mos-42"><p>Bookmark this</p></div><p>{}</p></div>'),
            ("carnewschina", '<div class="article_detail__content"><p>{}</p><div class="nwsl-adv"><p>Join today</p></div></div>'),
            ("cnbc", '<div class="ArticleBody-articleBody"><div class="InlineImage-imageEmbed"><p>Image caption</p></div><p>{}</p></div>'),
        ]:
            with self.subTest(source=source_id):
                doc = parse_html(markup.format(self.copy).encode())
                body, _ = extract_body(doc, {}, self.row, dict(self.source, id=source_id))
                self.assertEqual(body, [self.copy.strip()])

    def test_cached_widget_cleanup_is_idempotent(self):
        for source_id, lines in [
            ("bbc", ["ByReporter", "Published15 December", self.copy, "Related topics", "Unrelated headline"]),
            ("carnewschina", [self.copy, "Trusted by industry professionals for 16 years", "Newsletter"]),
            ("independent-uk", ["Already a member? Log in", self.copy]),
        ]:
            cleaned = editorial_copy(source_id, lines)
            self.assertEqual(cleaned, [self.copy])
            self.assertEqual(editorial_copy(source_id, cleaned), cleaned)

    def read(self, *, credit='Example Press', extra='', author='Staff', canonical=None, src='event.jpg', scope='publisher_owned'):
        html = f'''<html><head><link rel="canonical" href="{canonical or self.url}">
          <meta property="og:image" content="/images/{src}"><meta name="author" content="{author}">{extra}</head>
          <body><article><h1>Market update</h1>
          <figure><img src="/images/{src}"><figcaption>{credit}</figcaption></figure>
          <div class="article-body"><p>{self.copy}</p><aside><p>Related news</p></aside></div>
          </article></body></html>'''
        image = io.BytesIO()
        Image.new('RGB', (320, 180)).save(image, 'JPEG')

        class Client:
            hosts = {'press.example'}

            def retrieve(_, url, limit=None, *, article_image=False):
                return html.encode() if url == self.url else image.getvalue()

        source = {**self.source, "morning_reader": {"content": {**self.source["morning_reader"]["content"], "photo_scope": scope}}}
        return read_story(self.row, source, Client())

    def test_owned_photo_and_full_body(self):
        with tempfile.TemporaryDirectory() as tmp, patch('reader.MEDIA', Path(tmp)):
            result = self.read()
            self.assertEqual(result['paragraphs'], [self.copy.strip()])
            self.assertEqual(result['image']['credit'], 'Example Press')
            self.assertTrue((Path(tmp) / Path(result['image']['src']).name).exists())

    def test_publisher_rss_recovers_matching_full_text_only(self):
        from urllib.error import HTTPError
        from reader import full_text_items

        class FeedClient:
            hosts = {"press.example"}
            def retrieve(_, url):
                if url == self.url:
                    raise HTTPError(url, 403, "HTTP response", {}, None)
                return f"""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
                  <item><title>Market update</title><link>{self.url}</link><dc:creator>Staff</dc:creator>
                  <content:encoded><![CDATA[Market update
                  {self.copy}
                  Further details are available in the company filing.]]></content:encoded></item>
                  <item><link>https://press.example/teaser</link><description>Excerpt</description></item>
                  </channel></rss>""".encode()

        client = FeedClient()
        source = {**self.source, "morning_reader": {**self.source["morning_reader"], "route": "https://press.example/rss"}}
        items = full_text_items(source, client)
        self.assertEqual(list(items), [self.url])
        item = items[self.url]
        result = read_story(self.row, source, client, feed_item=item)
        self.assertEqual(result["bodyOrigin"], "publisher_rss")
        self.assertEqual(result["paragraphs"][0], self.copy.strip())
        self.assertEqual(len(result["paragraphs"]), 2)
        self.assertEqual(result["author"], "Staff")
        self.assertNotIn("image", result)
        restricted = b'<html><body><article><p>Subscribe to continue reading.</p></article></body></html>'
        with patch.object(client, "retrieve", return_value=restricted):
            denied = read_story(self.row, source, client, feed_item=item)
            self.assertNotIn("paragraphs", denied)
            self.assertEqual(denied["status"], "Access restricted")
        disallowed = {**source, "morning_reader": {**source["morning_reader"], "content": {"body": False, "photo": False}}}
        self.assertNotIn("paragraphs", read_story(self.row, disallowed, client, feed_item=item))
        item.find("link").text += "-different"
        self.assertNotIn("paragraphs", read_story(self.row, source, client, feed_item=item))
        item.find("link").text = self.url
        item.find("{http://purl.org/rss/1.0/modules/content/}encoded").text = self.copy + " Read more"
        self.assertNotIn("paragraphs", read_story(self.row, source, client, feed_item=item))

    def test_foreign_body_under_an_english_headline_is_excluded_before_caching_a_photo(self):
        copy = "La banque centrale annonce une nouvelle décision sur les taux et le financement des entreprises. " * 3
        with tempfile.TemporaryDirectory() as tmp, patch('reader.MEDIA', Path(tmp)), patch.object(self, 'copy', copy):
            result = self.read()
            self.assertEqual(result['status'], 'unsupported_language')
            self.assertNotIn('paragraphs', result)
            self.assertNotIn('image', result)
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_agency_and_uncredited_assets(self):
        with tempfile.TemporaryDirectory() as tmp, patch('reader.MEDIA', Path(tmp)):
            for credit in ('Example Press / AFP', 'Photograph supplied by a partner', ''):
                self.assertNotIn('image', self.read(credit=credit))
            self.assertNotIn('image', self.read(src='default-image.jpg'))
            self.assertNotIn('paragraphs', self.read(credit='', author='Reuters'))
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_article_photo_scope_keeps_agency_credit_and_uncredited_caption(self):
        with tempfile.TemporaryDirectory() as tmp, patch('reader.MEDIA', Path(tmp)):
            photo = self.read(credit="The two executives meet at GITEX.", scope="article_photos")["image"]
            self.assertEqual(photo["credit"], "")
            self.assertEqual(photo["alt"], "The two executives meet at GITEX.")
            self.assertTrue((Path(tmp) / Path(photo["src"]).name).is_file())
            agency = self.read(credit="The central bank in Abu Dhabi. AFP", scope="article_photos")
            self.assertEqual(agency["image"]["credit"], "AFP")
            self.assertNotIn("image", self.read(credit="The central bank in Abu Dhabi. AFP", scope="publisher_owned"))
            self.assertNotIn("image", self.read(credit="Photo supplied by a partner", scope="publisher_owned"))
            self.assertNotIn("image", self.read(credit="", scope="article_photos", src="default-image.jpg"))

    def test_structured_photo_credit_in_separate_image_object(self):
        schema = """<script type="application/ld+json">{"@graph":[
            {"@type":"NewsArticle","url":"https://press.example/news/event","image":{"@id":"#hero"}},
            {"@type":"ImageObject","@id":"#hero","contentUrl":"/images/event.jpg","creditText":"Example Press"},
            {"@type":"ImageObject","@id":"#logo","contentUrl":"/logo.jpg","creditText":"Other outlet"}
        ]}</script>"""
        with tempfile.TemporaryDirectory() as tmp, patch("reader.MEDIA", Path(tmp)):
            result = self.read(credit="", extra=schema)
            self.assertEqual(result["image"]["credit"], "Example Press")
            self.assertEqual(result["image"]["origin"], "https://press.example/images/event.jpg")

    def test_restricted_and_mismatched_pages(self):
        restricted = '<script type="application/ld+json">{"@type":"NewsArticle","isAccessibleForFree":false}</script>'
        for result in (self.read(extra=restricted), self.read(canonical=self.url + '-other')):
            self.assertNotIn('paragraphs', result)
            self.assertNotIn('image', result)

    def test_wam_public_story_must_match_the_card_and_agency_dateline(self):
        import json
        from reader import wam_article

        class Client:
            slug = 'abc'
            body = '<p>ABU DHABI (WAM) -- Original agency copy.</p>'

            def retrieve(self, url):
                self.called = url
                return json.dumps({'shortCode': self.slug, 'title': 'Trade', 'body': self.body})

        client = Client()
        row = {'url': 'https://www.wam.ae/en/article/abc-trade', 'title': 'Trade'}
        source = {'publisher': 'WAM', 'morning_reader': {'article_api': 'https://www.wam.ae/api/app/articles/GetArticleBySlug'}}
        doc, record = wam_article(row, source, client)
        self.assertIn('Original agency copy.', doc.text_content())
        self.assertEqual(record['author'], 'WAM')
        self.assertTrue(client.called.endswith('?slug=abc-trade'))
        client.body = '<p>Other provider</p>'
        with self.assertRaisesRegex(ValueError, 'authorship'):
            wam_article(row, source, client)
        client.slug = 'other'
        with self.assertRaisesRegex(ValueError, 'identity'):
            wam_article(row, source, client)

    def test_backfill_revisits_missing_photo_and_keeps_cached_copy_on_timeout(self):
        import json
        from datetime import datetime, timezone
        import reader

        now = datetime.now(timezone.utc)
        source = {**self.source, "publisher_url": self.url, "routes": [self.url],
                  "permissions": {k: "owner_reported" for k in ("collect_article", "store_body", "display_body", "fetch_photo", "cache_photo", "display_photo")}}
        source["morning_reader"] = {"cache_days": 8, "content": self.source["morning_reader"]["content"]}
        row = {**self.row, "id": "card", "source": "example", "issued": now.isoformat()}
        state = {"items": {"card": row}, "editions": [{"today": ["card"], "archive": ["card"]}]}
        prior = {"parser": reader.PARSER_VERSION, "photoVersion": reader.PHOTO_VERSION,
                 "source": "example", "url": self.url, "status": "read", "paragraphs": [self.copy],
                 "policy": source["morning_reader"]["content"]}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            cache = folder / "reader.json"
            cache.write_text(json.dumps({"card": prior}))
            with patch.object(reader, "DATA", folder), patch.object(reader, "MEDIA", folder / "media"), patch.object(reader, "CACHE", cache), patch.object(reader, "read_story", return_value={**prior, "paragraphs": [], "status": "curl: timeout"}) as fetch:
                reader.enrich(state, [source], now)
                fetch.assert_not_called()
                reader.enrich(state, [source], now, retry=True)
                fetch.assert_called_once()
                self.assertEqual(json.loads(cache.read_text())["card"]["paragraphs"], [self.copy])

    def test_registered_image_cdn_respects_published_rules_and_asset_response(self):
        from types import SimpleNamespace
        from urllib.error import HTTPError
        from transport import Client

        host = "media.press.example"
        image = "https://" + host + "/photo"
        for policy_status, rules, image_status, expected in (
            (403, b"", 200, "ok"),
            (200, b"User-agent: *\nDisallow: /photo\n", 200, "robots"),
            (403, b"", 403, "http"),
        ):
            calls = []
            def respond(command, *, stdout, **kwargs):
                url = command[command.index("--url") + 1]
                calls.append(url)
                robots = url.endswith("/robots.txt")
                status = policy_status if robots else image_status
                Path(command[command.index("--dump-header") + 1]).write_bytes(
                    f"HTTP/1.1 {status} response\r\nContent-Type: application/octet-stream\r\n\r\n".encode())
                stdout.write(rules if robots else b"image bytes")
                return SimpleNamespace(returncode=0)
            with self.subTest(expected), patch("transport.subprocess.run", side_effect=respond):
                client = Client({host}, media_hosts={host})
                if expected == "ok":
                    self.assertEqual(client.retrieve(image, article_image=True), b"image bytes")
                    with self.assertRaisesRegex(ValueError, "robots"):
                        client.retrieve(image)
                elif expected == "robots":
                    with self.assertRaisesRegex(ValueError, "robots"):
                        client.retrieve(image, article_image=True)
                    self.assertNotIn(image, calls)
                else:
                    with self.assertRaises(HTTPError):
                        client.retrieve(image, article_image=True)
