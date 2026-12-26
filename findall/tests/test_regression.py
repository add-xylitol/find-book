"""Cases uncovered during full private Mini replay."""

import unittest
from unittest.mock import patch
from findall import delivery, pg_catalog, online
from findall.engine import Engine
from findall.tasks import Books, Job


class Regression(unittest.TestCase):
    def test_unrequested_substitute(self):
        for q in [
            "红楼梦 80回本",
            "《红楼梦》人民文学出版社",
            "红楼梦 罗贯中 PDF",
            "红楼梦 缩写本",
            "红楼梦 第3版",
            "三国演义 1998 PDF",
        ]:
            self.assertIsNone(delivery.match(q, {"title": "红楼梦"}), q)
        for q in ["《红楼梦》PDF", "红楼梦 曹雪芹", "请帮我找红楼梦电子书"]:
            self.assertEqual(delivery.match(q, {"title": "红楼梦"})["number"], 24264)

    def test_explicit_author_should_override_store_title(self):
        eng = Engine()
        books = Books(eng, None)
        self.addCleanup(eng.cache.db.close)
        self.addCleanup(books.sources.pool.shutdown)
        self.addCleanup(books.sources.domestic.shutdown)
        plan = dict(
            title="货币金融学",
            author="弗雷德里克·S·米什金",
            original="The Economics of Money, Banking, and Financial Markets",
            uncertain=False,
        )
        q = "货币金融学 米什金"
        wrong = dict(
            title=plan["title"],
            author="钱水土",
            source="微信读书",
            ref="https://weread.qq.com/web/reader/a",
            kind="store",
            note="钱水土",
        )
        right = dict(
            wrong, author="弗雷德里克·米什金", ref="https://weread.qq.com/web/reader/b"
        )
        for hits in ([wrong], [wrong, right]):
            books.sources.get = lambda name, p: (
                hits if name == "微信读书" else [],
                "live",
            )
            ans = books.lookup(Job(), q, eng.search(q), plan)
            self.assertEqual(
                [h["author"] for h in ans["items"]],
                ["弗雷德里克·米什金"] if len(hits) == 2 else [],
            )

    def test_homonym(self):
        eng = Engine()
        books = Books(eng, None)
        self.addCleanup(eng.cache.db.close)
        self.addCleanup(books.sources.pool.shutdown)
        self.addCleanup(books.sources.domestic.shutdown)

        def get(name, plan):
            hits = []
            if name == "维基文库":
                hits.append(
                    dict(
                        source=name,
                        title=plan["title"],
                        note="原文目录",
                        kind="text",
                        ref="https://en.wikisource.org/?curid=123",
                    )
                )
            return hits, "live"

        books.sources.get = get
        with patch(
            "findall.pg_catalog.lookup",
            return_value=[
                {
                    "title": "Hyperion",
                    "source": "Project Gutenberg",
                    "ref": "https://www.gutenberg.org/ebooks/999",
                    "kind": "text",
                    "note": "Longfellow, Henry Wadsworth",
                    "catalog_id": 999,
                    "author": "Longfellow, Henry Wadsworth",
                    "languages": ["en"],
                }
            ],
        ):
            for name, by in [("海伯利安", "丹·西蒙斯"), ("Hyperion", "Dan Simmons")]:
                q = name + " " + by
                ans = books.lookup(
                    Job(),
                    q,
                    eng.search(q),
                    dict(title=name, author=by, original="Hyperion", uncertain=False),
                )
                self.assertNotEqual(ans["state"], "readable")
                self.assertIn("Dan Simmons", ans["items"][0]["note"])
                self.assertFalse(
                    any("Longfellow" in i.get("note", "") for i in ans["items"])
                )
                self.assertTrue(
                    any("Dan Simmons" in i.get("note", "") for i in ans["items"])
                )

    def test_online_name(self):
        row = dict(
            source="Project Gutenberg",
            catalog_id=76,
            languages=["en"],
            ref="https://www.gutenberg.org/ebooks/76",
            author="Twain, Mark, 1835-1910",
            title="Adventures of Huckleberry Finn",
        )
        q = "The " + row["title"]
        plan = {"author": "Mark Twain", "title": q}
        self.assertEqual(delivery.match(q, plan, [row])["number"], 76)
        self.assertEqual(delivery.match(q + " Mark Twain", plan, [row])["number"], 76)
        self.assertIsNone(delivery.match(q + " James", plan, [row]))
        self.assertIsNone(delivery.match(q, dict(plan, guessed=True), [row]))
        self.assertIsNone(delivery.match(q, plan, [dict(row, catalog_id=77)]))

    def test_rdf_required(self):
        book = dict(
            author="Wells, H. G. (Herbert George), 1866-1946",
            lang="en",
            title="The Time Machine",
            number=35,
        )
        record = b"""<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
        xmlns:pg="http://www.gutenberg.org/2009/pgterms/" xmlns:dc="http://purl.org/dc/terms/">
        <pg:ebook rdf:about="ebooks/35">
        <dc:title>The Time Machine</dc:title>
        <dc:rights>Public domain in the USA.</dc:rights>
        <dc:creator><pg:agent><pg:name>Wells, H. G. (Herbert George)</pg:name></pg:agent></dc:creator>
        <dc:language><rdf:Description><rdf:value>en</rdf:value></rdf:Description></dc:language>
        </pg:ebook></rdf:RDF>"""
        pg_catalog.validate_record(record, book)
        for wrong in [
            b"broken",
            record.replace(b"Public domain", b"Copyright"),
            record.replace(b"ebooks/35", b"ebooks/34"),
            record.replace(b"Wells", b"James"),
            record.replace(b"Machine", b"Traveller"),
            record.replace(b">en<", b">fr<"),
        ]:
            with self.assertRaises(ValueError):
                pg_catalog.validate_record(wrong, book)
        with patch("findall.pg_catalog.fetch", side_effect=[record, b"[eBook #36]"]):
            with self.assertRaises(ValueError):
                pg_catalog.public_text(book)

    def test_apple_json_only(self):
        with patch("findall.online.requests.get") as get:
            resp = get.return_value.__enter__.return_value
            resp.headers = {"Content-Type": "text/javascript; charset=utf-8"}
            resp.url = "https://itunes.apple.com/search"
            resp.iter_content.return_value = [b'{"results":[]}']
            self.assertEqual(online.itunes({"title": "Test"}), [])
            resp.iter_content.return_value = [b"callback({})"]
            with self.assertRaises(ValueError):
                online.itunes({"title": "Test"})
