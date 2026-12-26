import concurrent.futures as cf
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

import requests
from findall.engine import Cache, Engine, isbn13, read
from findall.server import make_server
from findall.sources import Unavailable


class Books(unittest.TestCase):
    def setUp(self):
        self.engine = Engine(
            wiki=lambda t: [],
            reading=lambda: dict(read("reading"), checked=int(time.time())),
        )
        self.query = self.engine.search

    def test_editions_do_not_merge(self):
        self.assertEqual(len(self.query("暗时间")["items"]), 3)
        self.assertEqual(len(self.query("刘未鹏 暗时间 第2版")["items"]), 2)
        self.assertEqual(
            self.query("暗时间 2022 第2版")["items"][0]["isbn"], "9787121432408"
        )
        self.assertEqual(self.query("暗时间 2025 初版")["state"], "conflict")

    def test_isbn(self):
        self.assertEqual(isbn13("0-306-40615-2"), "9780306406157")
        self.assertFalse(isbn13("9787121511164"))
        self.assertEqual(self.query("978-7-121-51116-5")["items"][0]["year"], "2025")
        self.assertEqual(self.query("真需求 9787121511165")["state"], "conflict")
        self.assertEqual(self.query("9787121511164", True)["state"], "invalid")

    def test_misleading_prefix(self):
        self.assertFalse(self.query("人类灭绝 高野和明")["items"])
        self.assertEqual(self.query("置身事内 兰小欢")["items"][0]["id"], "Q114154910")

    def test_character_is_not_book(self):
        self.engine.wiki = lambda t: [
            dict(
                id="Q123",
                title="Jay Gatsby",
                note="protagonist of the novel The Great Gatsby",
                aliases=[t],
            )
        ]
        self.assertEqual(self.query("The Great Gatsby", True)["state"], "empty")

    def test_incomplete_constraint(self):
        answer = self.query("真需求 王某某")
        self.assertEqual(answer["state"], "choose")

    def test_author_priority(self):
        self.assertEqual(self.query("经济学原理 曼昆")["items"][0]["id"], "Q12746768")
        self.assertIn("Lem", self.query("其主之声 莱姆")["items"][0]["note"])
        self.assertIn("Brian Christian", self.query("人机对齐")["items"][0]["note"])

    def test_format_and_identity(self):
        self.assertEqual(self.query("真需求 梁宁 PDF")["state"], "format_missing")
        self.assertEqual(self.query("暗时间 梁宁")["state"], "conflict")
        self.assertEqual(self.query("动手学深度学习 PDF", True)["state"], "readable")
        self.assertEqual(self.query("动手学深度学习 EPUB")["state"], "format_missing")
        self.assertEqual(
            self.query("动手学深度学习 MXNet PDF")["state"], "format_missing"
        )
        self.assertEqual(
            self.query("刘未鹏写的，讲怎么利用零碎时间思考")["state"], "choose"
        )
        self.assertEqual(self.query("暗时间 英文版")["state"], "unknown")

    def test_open_metadata_not_full_text(self):
        hit = self.query("Exploring Digital Legal Landscapes")
        self.assertEqual(hit["state"], "candidate")
        self.assertEqual(hit["items"][0]["source"], "DOAB")

    def test_errors_do_not_poison_negative_cache(self):
        def fail(title):
            raise Unavailable("maxlag")

        self.engine.wiki = fail
        self.assertEqual(self.query("Unseen Test Title", True)["state"], "retry")
        self.engine.wiki = lambda t: []
        self.assertEqual(self.query("Unseen Test Title", True)["state"], "empty")
        self.assertEqual(self.query("Unseen Test Title", True)["via"], "cache")

    def test_live_result_expiry(self):
        calls = []

        def call():
            calls.append(1)
            return 1

        cache = self.engine.cache
        cache.get("temp", call, ttl=-1)
        cache.get("temp", call)
        self.assertEqual(len(calls), 2)

    def test_coalescing(self):
        barrier = threading.Barrier(8)
        calls = []

        def remote(t):
            calls.append(1)
            time.sleep(0.07)
            return []

        self.engine.wiki = remote

        def run(_):
            barrier.wait(timeout=4)
            return self.query("Concurrent Query", True)["state"]

        with cf.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(list(pool.map(run, range(8))), ["empty"] * 8)
        self.assertEqual(len(calls), 1)

    def test_persistence(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cache.db"
            one = Cache(path)
            one.get("a", lambda: 123)
            one.db.close()
            two = Cache(path)
            self.assertEqual(two.get("a", lambda: 999), (123, "cache"))
            two.db.close()

    def test_real_http(self):
        server = make_server(0, engine=self.engine)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = "http://127.0.0.1:%d/lookup" % server.server_port
            for invalid in ({"q": None}, {"q": " "}, {"q": "a" * 181}, []):
                self.assertEqual(
                    requests.post(url, json=invalid, timeout=3).status_code, 400
                )
            self.assertEqual(
                requests.post(url, json={"q": "暗时间"}, timeout=3).json()["state"],
                "choose",
            )
            self.assertEqual(
                requests.post(url, data="q=abc", timeout=3).status_code, 415
            )
        finally:
            server.shutdown()
            server.server_close()

    def tearDown(self):
        self.engine.cache.db.close()
