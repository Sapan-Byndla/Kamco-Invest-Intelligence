import io
import tempfile
import unittest

import fixture_register
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image
import group_photos


class GroupPhotoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture_register.install(cls)

    def test_amp_photo_cache_and_permission_withdrawal(self):
        now = datetime.fromisoformat("2026-12-13T06:00:00+03:00")
        row = {"url": "https://www.alraimedia.com/ampArticle/10885578", "title": "Burgan Bank"}
        page = b'<html><head><link rel="canonical" href="https://www.alraimedia.com/article/10885578/bank"><meta property="og:image" content="/images/bond.jpg"></head><body><article><h1>Burgan Bank</h1></article></body></html>'
        raster = io.BytesIO()
        Image.new("RGB", (300, 200)).save(raster, format="JPEG")
        client = Mock(hosts={"www.alraimedia.com"})
        client.retrieve.side_effect = [page, raster.getvalue()]
        with tempfile.TemporaryDirectory() as folder, patch("group_photos.Client", return_value=client):
            data = Path(folder)
            group_photos.refresh([row], data, now)
            self.assertEqual(row["photoStatus"], "cached")
            self.assertTrue((data / "group-media" / Path(row["image"]["src"]).name).exists())
            group_photos.refresh([row], data, now)
            self.assertEqual(client.retrieve.call_count, 2)
            with patch("group_photos.photo_sources", return_value={}):
                group_photos.refresh([row], data, now)
            self.assertNotIn("image", row)
            group_photos.prune(data, [{"stories": [row]}])
            self.assertFalse(list((data / "group-media").iterdir()))

    def test_body_only_grant_translation_and_withdrawal(self):
        now = datetime.fromisoformat("2026-12-13T06:00:00+03:00")
        url = "https://press.example/news/burgan"
        row = {"url": url, "title": "Burgan Bank opens a branch", "language": "en"}
        lines = ["Burgan Bank announced that it will open a new branch in Kuwait next week.",
                 "The new branch will serve local customers and expand the bank’s existing network."]
        page = ("<html><article>" + "".join(f"<p>{p}</p>" for p in lines) + "</article></html>").encode()
        source = {"id": "test", "publisher": "Test Press", "publisher_url": url, "routes": [url],
                  "morning_reader": {"cache_days": 8, "content": {"body": True}}}
        client = Mock()
        client.retrieve.return_value = page
        ar = ["الفقرة الأولى", "الفقرة الثانية"]
        with tempfile.TemporaryDirectory() as folder, patch("group_photos.Client", return_value=client), \
             patch("group_photos.translate_batch", return_value=ar) as translate, \
             patch("group_photos.photo_sources") as allowed:
            def refresh():
                group_photos.refresh([row], Path(folder), now, include_body=True)
            allowed.side_effect = [{}, {"press.example": source}] * 2 + [{}, {}]
            refresh()
            self.assertEqual(row["body"]["en"], lines)
            self.assertEqual(row["body"]["ar"], ar)
            self.assertNotIn("image", row)
            refresh()
            client.retrieve.assert_called_once_with(url)
            translate.assert_called_once()
            refresh()
            self.assertNotIn("body", row)
