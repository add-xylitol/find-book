"""The same HTTPS entry, search and checked files for every browser."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

import requests
from findall import pg_catalog, server
from findall.engine import Engine
from findall.tasks import Books, Jobs, Job


class Website(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(pg_catalog, "CACHE", self.root))
        engine = Engine()
        self.books = Books(engine, None, public=True)
        self.books.sources.get = lambda *_: ([], "live")
        self.jobs = Jobs(self.books)
        self.addCleanup(engine.cache.db.close)
        for p in (self.jobs.pool, self.books.sources.pool, self.books.sources.domestic):
            self.addCleanup(p.shutdown)

    def serve(self):
        http = self.enterContext(
            server.make_server(0, engine=self.books.engine, jobs=self.jobs)
        )
        Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.shutdown)
        self.url = "http://127.0.0.1:" + str(http.server_port)

    def test_one_page_no_secondary_channel(self):
        self.serve()
        pages = [
            requests.get(
                self.url + "/?app=findall" + extra, headers={"User-Agent": ua}
            ).text
            for ua, extra in [("iPhone", ""), ("Desktop", "&public=1")]
        ]
        self.assertEqual(pages[0], pages[1])
        for forbidden in (
            "扫码",
            "配对",
            "Reader.",
            "find.device",
            "reader.js",
            "/connect",
            "find.owner",
            "个人下载额度",
        ):
            self.assertFalse(forbidden in pages[0], forbidden)
        self.assertEqual(requests.get(self.url + "/reader.js").status_code, 404)
        self.assertEqual(
            requests.post(self.url + "/link/ask", json={}).status_code, 404
        )

    def book(self, author="顾千里", title="海上的九座灯塔"):
        from findall import site_library

        self.enterContext(patch.object(site_library, "ROOT", self.root))
        data = b"%PDF-1.7\n" + author.encode() * 140 + b"%%EOF"
        key = hashlib.sha256(data).hexdigest() + ".pdf"
        (self.root / key).write_bytes(data)
        entry = dict(
            title=title,
            author=author,
            lang="zh",
            files=[dict(key=key, bytes=len(data), pages=8)],
        )
        (self.root / (key.split(".")[0] + ".json")).write_text(json.dumps(entry))
        site_library.catalog.cache_clear()
        self.addCleanup(site_library.catalog.cache_clear)
        return key, data

    def lookup(self, q, selected=None):
        job = Job()
        job.selected = selected
        self.books.run(job, q)
        return job.answer

    def test_public_files_and_author_choice(self):
        key, data = self.book()
        self.serve()
        with patch("findall.file_store.lookup", side_effect=AssertionError):
            for q in [
                "海上的九座灯塔",
                "顾千里的《海上的九座灯塔》",
                "请帮我找一本《海上的九座灯塔》PDF",
            ]:
                found = self.lookup(q)
                self.assertEqual(found["state"], "download", found)
                self.assertEqual(found["items"][0]["files"][0]["path"], "/files/" + key)
            answer = self.lookup("顾千里")
            self.assertEqual(answer.get("intent"), "author", answer)
            self.assertTrue(answer["items"][0]["ready"])
            self.assertEqual(
                self.lookup("顾千里", answer["items"][0])["state"], "download"
            )
            self.assertEqual(requests.get(self.url + "/files/" + key).content, data)
            part = requests.get(
                self.url + "/files/" + key, headers={"Range": "bytes=1-15"}
            )
            self.assertEqual((part.status_code, part.content), (206, data[1:16]))
            (self.root / key).write_bytes(b"bad")
            self.assertEqual(requests.get(self.url + "/files/" + key).status_code, 404)
            self.assertNotEqual(self.lookup("海上的九座灯塔")["state"], "download")

    def test_disambiguate_before_returning_any_file(self):
        self.book("顾千里")
        self.book("陈万山")
        a = self.lookup("海上的九座灯塔")
        self.assertEqual(a["state"], "confirm", a)
        self.assertEqual({x["author"] for x in a["items"]}, {"顾千里", "陈万山"})
        for x in a["items"]:
            result = self.lookup("海上的九座灯塔", x)
            self.assertEqual(result["state"], "download")
            self.assertEqual(result["items"][0]["author"], x["author"])

    def test_no_guessing_or_unlisted_files(self):
        self.book()
        from findall import site_library

        for q in (
            "海上的九座灯塔 EPUB",
            "海上的九座灯塔 英文版",
            "海上的九座灯塔 李白",
            "海上的九座灯塔 影印版",
            "海上的九座灯塔 2019年",
            "海上的九座灯塔 ISBN 9787121432408",
        ):
            self.assertFalse(site_library.matches(q), q)
        raw = b"not released"
        key = hashlib.sha256(raw).hexdigest() + ".pdf"
        (self.root / key).write_bytes(raw)
        self.assertIsNone(site_library.resolve(key))
