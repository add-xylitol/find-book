"""No network or account required for these edge cases."""

import hashlib
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

from findall import acquire, file_store, transfers, public_files, cascade, delivery
from findall.ops import book_client
from findall.tasks import Job


class Receipts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "ledger.db"
        self.db = transfers.Ledger(self.path)
        self.digest = "a" * 64
        self.file = "/files/" + self.digest + ".epub"
        self.start = lambda: self.db.start({"channel": "web", "path": self.file})["id"]
        self.uid = self.start()
        self.body = {"id": self.uid, "digest": self.digest}

    def mark(self, a, b):
        self.db.mark(self.uid, self.file, 100, a, b)

    def test_gap_retry_and_reconnect(self):
        self.mark(50, 99)
        self.mark(0, 44)
        self.mark(50, 99)
        self.mark(41, 48)
        self.assertFalse(self.db.confirm(self.body)["ok"])
        self.assertEqual(self.db.summary()["completed"], 0)
        self.mark(47, 58)
        self.assertFalse(self.db.confirm(dict(self.body, digest="b" * 64))["ok"])
        self.assertTrue(self.db.confirm(self.body)["counted"])
        self.assertFalse(transfers.Ledger(self.path).confirm(self.body)["counted"])
        self.assertEqual(self.db.summary()["completed"], 1)

    def test_no_ticket_no_charge(self):
        self.db.mark("missing", self.file, 100, 0, 99)
        self.db.mark(self.uid, self.file + ".pdf", 100, 0, 99)
        self.assertFalse(self.db.confirm(self.body)["ok"])
        self.assertEqual(self.db.summary()["bytes"], 0)

    def test_parallel_ack(self):
        self.mark(0, 99)
        with ThreadPoolExecutor(4) as pool:
            replies = list(pool.map(self.db.confirm, [self.body] * 5))
        self.assertEqual(sum(r["counted"] for r in replies), 1)
        uid = self.start()
        self.db.mark(uid, self.file, 100, 0, 99)
        self.db.confirm(dict(self.body, id=uid))
        self.assertEqual(self.db.summary()["completed"], 2)
        self.assertEqual(self.db.summary()["distinctFiles"], 1)


class Files(unittest.TestCase):
    def test_only_signed_search_result(self):
        with patch("subprocess.run") as command:
            for url in [
                "https://example.org/book/123/test",
                "file:///tmp/book.pdf",
                "https://z-library.sk/book/123/other",
            ]:
                self.assertEqual(
                    book_client.fetch("书", url, "EPUB", recent=[])["status"], "error"
                )
            command.assert_not_called()

    def test_request_binding(self):
        relay = cascade.Relay()
        relay.poll(0)
        with ThreadPoolExecutor(1) as pool:
            f = pool.submit(relay.request, "书", 1, source="approved", format="EPUB")
            t = relay.poll(0.5)["id"]
            self.assertFalse(relay.receive("stale", b"ignore"))
            self.assertFalse(relay.complete(dict(id=t, status="live")))
            self.assertTrue(relay.receive(t, b"content"))
            self.assertFalse(relay.receive(t, b"duplicate"))
            self.assertEqual(f.result()["data"], b"content")

    def test_wrong_edition_and_author(self):
        plan = dict(title="深度工作", author="卡尔纽波特")
        row = dict(
            name="深度工作",
            authors=["卡尔·纽波特"],
            language="Chinese",
            extension="EPUB",
        )
        ans = dict(items=[], state="candidate")
        for q in (
            "深度工作 第4版",
            "深度工作 原版扫描",
            "深度工作 另一个作者",
            "深度工作 英文版",
        ):
            self.assertIsNone(acquire.pick(plan, q, [row], ans))
        for bad in [
            dict(language="English"),
            dict(authors=["别人"]),
            dict(name="深度工作：导读"),
        ]:
            self.assertIsNone(acquire.pick(plan, "深度工作", [dict(row, **bad)], ans))
        self.assertEqual(acquire.pick(plan, "深度工作", [row], ans), row)
        self.assertIsNone(
            acquire.pick(dict(plan, guessed=True), "深度工作", [row], ans)
        )

    def test_html_rejected_before_storage(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with self.assertRaises(ValueError):
                file_store.register(
                    "故事",
                    b"<html>" + b"x" * 900,
                    "PDF",
                    {"title": "故事"},
                    {"title": "故事"},
                    root,
                )
            self.assertFalse(file_store.lookup("故事", root))
            self.assertEqual(list(root.iterdir()), [])

    def test_third_party_redirect_blocked(self):
        with patch("findall.public_files.requests.get") as get:
            r = get.return_value.__enter__.return_value
            r.status_code = 302
            r.headers = {"Location": "https://other.example/book.pdf"}
            with self.assertRaises(ValueError):
                public_files.read_url("https://site.example/book.pdf", {"site.example"})
            self.assertEqual(get.call_count, 1)

    def test_automatic_fallback(self):
        book = dict(title="文学", number=1234, lang="zh")
        raw = (
            "[EBook #1234]\n*** START OF THE PROJECT GUTENBERG EBOOK 1234 ***\n"
            + "文字" * 1000
            + "\n*** END OF THE PROJECT GUTENBERG EBOOK 1234 ***"
        ).encode()
        with (
            patch("findall.pg_catalog.validate_record"),
            patch("findall.pg_catalog.fetch"),
            patch("findall.public_files.read_url", side_effect=[b"not a book", raw]),
        ):
            job = Job()
            self.assertEqual(public_files.texts(book, job), raw)
            self.assertEqual(
                [e["count"] for e in job.events if e["stage"] == "source"], [0, 1]
            )
