import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
from findall import delivery, edition
from findall.tasks import Job


class DeliveryTest(unittest.TestCase):
    def test_scope(self):
        self.assertEqual(delivery.match("红楼梦 EPUB", {})["number"], 24264)
        self.assertEqual(delivery.match("道德经 PDF", {})["lang"], "zh")
        self.assertEqual(delivery.match("Pride and Prejudice", {})["lang"], "en")
        for q in [
            "《红楼梦新解》",
            "傲慢与偏见中文版",
            "红楼梦 简体",
            "红楼梦 第3版",
            "9787121511165",
            "真需求 PDF",
            "暗时间",
        ]:
            self.assertIsNone(delivery.match(q, {"title": "红楼梦"}), q)

    def test_unavailable_is_not_a_download(self):
        data = {"state": "catalog", "items": [{"ref": "https://example.org"}]}
        result = delivery.attach(Job(), "真需求 PDF", data)
        self.assertNotIn("files", result["items"][0])
        with patch(
            "findall.delivery.prepared", side_effect=ValueError("corrupt edition")
        ):
            job = Job()
            out = delivery.attach(job, "道德经", data)
            self.assertIn("file_issue", job.metrics)
            self.assertNotIn("files", out["items"][0])

    def test_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = (
                "*** START OF THE PROJECT GUTENBERG EBOOK 2345 ***\n第一章\n\n"
                + "有 & 无，难 < 易。\n" * 100
                + "\n第二章\n\n结尾。\n*** END OF THE PROJECT GUTENBERG EBOOK 2345 ***"
            ).encode()
            parts = edition.chapters(text, 2345, "zh")
            self.assertEqual(parts[1]["name"], "第二章")
            with self.assertRaises(ValueError):
                edition.chapters(text[:-10], 2345, "zh")
            with self.assertRaises(ValueError):
                edition.chapters(text, 1234, "zh")
            p = Path(tmp) / "book.epub"
            edition.epub(
                dict(
                    title="文集",
                    author="作者",
                    lang="zh",
                    ref="https://example.org",
                    chapters=parts,
                ),
                p,
            )
            with zipfile.ZipFile(p) as z:
                self.assertEqual(z.namelist()[0], "mimetype")
                self.assertEqual(z.getinfo("mimetype").compress_type, 0)
                self.assertIn("第二章", z.read("OEBPS/nav.xhtml").decode())
                ET.fromstring(z.read("OEBPS/c0.xhtml"))
            key = hashlib.sha256(p.read_bytes()).hexdigest()
            self.assertTrue(delivery.verified(p, key))
            p.write_bytes(b"invalid")
            self.assertFalse(delivery.verified(p, key))

    def test_only_catalog_id(self):
        row = {
            "title": "Example",
            "formats": ["EPUB"],
            "languages": ["en"],
            "ref": "https://example.com/ebooks/111",
            "source": "Project Gutenberg",
            "note": "Writer",
        }
        self.assertIsNone(delivery.match("Example", {}, [row]))
        row["ref"] = "https://www.gutenberg.org/ebooks/111"
        self.assertEqual(delivery.match("Example", {}, [row])["number"], 111)
        row.pop("formats")
        self.assertIsNone(delivery.match("Example", {}, [row]))
