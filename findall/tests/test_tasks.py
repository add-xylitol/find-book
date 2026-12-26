import gzip
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import requests

from findall import pg_catalog
from findall.engine import Engine
from findall.online import eligible, parse_weread, same_title
from findall.server import make_server
from findall.tasks import Job, Jobs, Books


class TestJobs(unittest.TestCase):
    def setUp(self):
        self.engine = Engine()
        self.books = Books(self.engine, None)
        self.plan = dict(
            title="活着", original="To Live", author="余华", uncertain=False
        )
        self.hit = dict(
            title="活着",
            ref="https://weread.qq.com/web/reader/xyz",
            author="余华",
            source="微信读书",
            id="wx",
            kind="store",
            note="余华",
        )

    def tearDown(self):
        self.books.sources.pool.shutdown()
        self.books.sources.domestic.shutdown()
        self.engine.cache.db.close()

    def parse(self, query, plan=None, hit=None):
        def get(name, _plan):
            if name == "维基数据":
                raise TimeoutError()
            return ([hit or self.hit] if name == "微信读书" else []), "live"

        self.books.sources.get = get
        job = Job()

        def invoke(_model, _query, callback, metrics):
            metrics.update(tool="find_books")
            return callback(plan or self.plan)

        with patch("findall.agent.invoke", invoke):
            self.books.run(job, query)
        return job.snapshot()

    def test_partial_success(self):
        snap = self.parse("活着")
        self.assertEqual(snap["result"]["state"], "platform")
        self.assertEqual(snap["result"]["items"][0]["ref"], self.hit["ref"])
        self.assertEqual(snap["result"]["metrics"]["tool"], "find_books")
        self.assertEqual(snap["events"][-1]["stage"], "done")
        self.assertIn("source", [e["stage"] for e in snap["events"]])
        self.assertTrue(
            all(a["ms"] <= b["ms"] for a, b in zip(snap["events"], snap["events"][1:]))
        )

    def test_store_is_not_pdf(self):
        self.assertEqual(self.parse("活着 PDF")["result"]["state"], "format_missing")

    def test_local_editions(self):
        plan = dict(title="暗时间", author="刘未鹏", original="", uncertain=False)
        ans = self.parse("暗时间", plan, dict(self.hit, title="暗时间（第2版）"))[
            "result"
        ]
        self.assertEqual(len(ans["items"]), 3)
        self.assertEqual(ans["state"], "choose")
        self.assertEqual(len(ans["related"]), 1)

    def test_guess_is_not_confirmation(self):
        self.assertEqual(
            self.parse("那个叫福贵的农民的故事")["result"]["state"], "candidate"
        )

    def test_public_parse_and_author(self):
        page = """<li class="wr_bookList_item"><a href="/web/reader/abc123"></a><p class="wr_bookList_item_title">活着</p><p class="wr_bookList_item_author"><a>余华</a></p></li>"""
        row = parse_weread(page)[0]
        self.assertTrue(eligible(self.plan, row))
        self.assertFalse(eligible(self.plan, dict(row, author="同名作者")))
        self.assertFalse(
            eligible(self.plan, dict(row, title="活着：后传", author="另一位"))
        )
        self.assertEqual(
            [], parse_weread(page.replace("/web/reader/", "https://example.test/"))
        )
        self.assertFalse(same_title("人类灭绝", "人类灭绝之后的动物"))
        self.assertFalse(eligible(dict(self.plan, isbn="9787121511165"), row))

    def test_screen_adaptation_subtitle_needs_author(self):
        plan = dict(title="长安的荔枝", author="马伯庸")
        book = dict(self.hit, title="长安的荔枝（同名影视原著）", author="马伯庸")
        self.assertTrue(eligible(plan, book))
        self.assertFalse(eligible(plan, dict(book, author="其他人")))
        self.assertFalse(eligible(plan, dict(book, title="长安的荔枝（观影指南）")))

    def test_model_fallback(self):
        self.books.sources.get = lambda name, plan: ([], "live")
        job = Job()
        with patch("findall.agent.invoke", side_effect=RuntimeError("private detail")):
            self.books.run(job, "暗时间")
        self.assertEqual(job.answer["state"], "choose")
        self.assertIn("fallback", job.metrics)
        self.assertNotIn("private detail", str(job.snapshot()))

    def test_official_feed(self):
        with tempfile.TemporaryDirectory() as temp:
            src = Path(temp) / "catalog.gz"
            dest = Path(temp) / "pg.sqlite3"
            with gzip.open(src, "wt") as text:
                text.write(
                    "Text#,Type,Issued,Title,Language,Authors\n1342,Text,1998-06-01,Pride and Prejudice,en,Jane Austen\n1343,Sound,2024-05-01,Audio,en,Other\n"
                )
            self.assertEqual(pg_catalog.build(src, dest, minimum=1), 1)
            with self.assertRaises(ValueError):
                pg_catalog.build(src, dest)
            self.assertEqual(
                pg_catalog.lookup(
                    dict(title="傲慢与偏见", original="Pride and Prejudice"), dest
                )[0]["ref"],
                "https://www.gutenberg.org/ebooks/1342",
            )
            self.assertEqual(pg_catalog.lookup(dict(title="Pride"), dest), [])
            self.assertEqual(
                pg_catalog.lookup(
                    dict(title="Pride and Prejudice", isbn="9787121511165"), dest
                ),
                [],
            )

    def test_private_api(self):
        jobs = Jobs(self.books)
        server = make_server(0, engine=self.engine, jobs=jobs)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        root = f"http://127.0.0.1:{server.server_port}"
        try:
            r = requests.post(root + "/jobs", json={"q": "9787121511164"}, timeout=3)
            self.assertEqual(r.status_code, 202)
            jobs.pool.shutdown()
            self.assertEqual(
                requests.get(root + "/jobs/" + r.json()["id"], timeout=3).json()[
                    "result"
                ]["state"],
                "invalid",
            )
            self.assertEqual(
                requests.get(root + "/jobs/unknown", timeout=3).status_code, 404
            )
            self.assertEqual(
                requests.post(root + "/jobs", json={"q": ""}, timeout=3).status_code,
                400,
            )
            self.assertEqual(
                requests.post(
                    root + "/jobs",
                    json={"q": "活着"},
                    headers={"Sec-Fetch-Site": "cross-site"},
                    timeout=3,
                ).status_code,
                403,
            )
            self.assertEqual(
                requests.post(
                    root + "/lookup", json={"q": "活着"}, timeout=3
                ).status_code,
                404,
            )
        finally:
            server.shutdown()
            server.server_close()
