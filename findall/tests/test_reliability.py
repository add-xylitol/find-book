"""Regression tests for delivery, cutoffs, query binding and failure isolation."""

from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from findall import (
    acquire,
    cascade,
    choices,
    classics,
    delivery,
    edition,
    public_files,
    public_supply as ps,
    waterfall,
)
from findall.engine import Cache, result
from findall.quality import Quality
from findall.tasks import Job, Jobs
from findall.transfers import Ledger


class Waterfall(unittest.TestCase):
    def test_bad_first_does_not_win_or_launch_unnecessary_route(self):
        bad = Mock(return_value=b"html")
        good = Mock(return_value=b"valid")
        unused = Mock()
        j = Job()

        def verify(raw):
            if raw != b"valid":
                raise ValueError("book")
            return raw

        self.assertEqual(
            waterfall.first_verified(
                j, [("a", bad), ("b", good), ("c", unused)], verify
            ),
            b"valid",
        )
        unused.assert_not_called()
        self.assertEqual(
            [e["via"] for e in j.events if e["stage"] == "source"], ["error", "live"]
        )

    def test_slow_loser_cooperatively_stops(self):
        started, stopped = Event(), Event()

        def slow(stop):
            started.set()
            if stop.wait(2):
                stopped.set()
            return b"late"

        def fast(stop):
            if not started.wait(1):
                raise TimeoutError()
            return b"verified"

        job = Job()
        self.assertEqual(
            waterfall.first_verified(
                job, [("slow", slow), ("fast", fast)], lambda data: data, delay=0.01
            ),
            b"verified",
        )
        self.assertTrue(stopped.wait(0.5))
        self.assertEqual(
            [e["via"] for e in job.events if e["stage"] == "source"], ["live", "skip"]
        )

    def test_timeout_is_a_retry_and_not_a_file(self):
        job = Job()
        with self.assertRaises(TimeoutError):
            waterfall.first_verified(
                job,
                [("slow", lambda stop: stop.wait(3))],
                lambda value: value,
                timeout=0.02,
            )
        self.assertEqual(job.events[-1]["via"], "timeout")
        job.metrics["acquire_issue"] = "timeout"
        self.assertEqual(
            choices.terminal(job, "书", result("empty", ""))["state"], "retry"
        )

    def test_no_repeat_failed_rdf_or_official(self):
        job = Job()
        b = dict(number=512, lang="zh", title="书", author="人")
        with patch("findall.pg_catalog.fetch", side_effect=ValueError) as fetch:
            for _ in range(2):
                with self.assertRaises(ValueError):
                    public_files.checked_record(b, job)
            fetch.assert_called_once()
        with patch.object(public_files, "read_url", side_effect=ValueError) as get:
            with self.assertRaises(ValueError):
                public_files.official("Think Bayes", job)
            self.assertIsNone(public_files.official("Think Bayes", job))
            get.assert_called_once()

    def test_ambiguous_authors_never_spend_a_download(self):
        plan = dict(title="同一个书名", author="第一位", guessed=False)
        rows = [
            dict(
                name=plan["title"],
                authors=[author],
                language="zh",
                extension="EPUB",
                url="approved",
            )
            for author in ("第一位", "第二位")
        ]
        ans = acquire.disambiguate(
            Job(), plan, plan["title"], rows, result("empty", "")
        )
        self.assertEqual(ans["state"], "confirm")
        self.assertEqual([x["author"] for x in ans["items"]], ["第一位", "第二位"])
        self.assertIsNone(
            acquire.disambiguate(
                Job(), plan, "同一个书名 第二位", rows, result("empty", "")
            )
        )

    def test_prefetch_does_not_spend_and_reuses_result(self):
        client = cascade.Cascade(SimpleNamespace(cache=Cache(":memory:")))
        self.addCleanup(client.engine.cache.db.close)
        self.addCleanup(client.pool.shutdown)
        row = dict(
            name="测试标题",
            authors=["测试作者"],
            extension="EPUB",
            language="zh",
            url="approved",
        )
        j = Job()
        j.emit("plan", "查询", title="测试标题", author="测试作者", guessed=False)
        j.acquire = True

        def src(name, key):
            return ([row] if name == cascade.ZLIB else []), "live"

        with (
            patch.object(client, "source", side_effect=src) as source,
            patch.object(
                acquire, "private_file", return_value={"state": "download"}
            ) as fetch,
        ):
            client.warm(j, "测试标题")
            client.warm(j, "测试标题")
            fetch.assert_not_called()
            answer = client.extend(j, "测试标题", result("empty", ""))
            self.assertEqual(answer["state"], "download")
            fetch.assert_called_once()
            self.assertEqual(
                sum(c.args[0] == cascade.ZLIB for c in source.call_args_list), 1
            )

    def test_prefetch_limited_is_not_retried_with_author(self):
        c = cascade.Cascade(SimpleNamespace(cache=Cache(":memory:")))
        self.addCleanup(c.engine.cache.db.close)
        self.addCleanup(c.pool.shutdown)
        j = Job()
        j.acquire = True
        j.emit("plan", "查询", title="测试标题", author="测试作者", guessed=False)
        with (
            patch.object(c, "source", return_value=([], "limited")) as read,
            patch.object(c, "transfer") as spend,
        ):
            c.extend(j, "测试标题 测试作者", result("empty", ""))
            self.assertEqual(j.metrics["acquire_issue"], "limited")
            self.assertEqual(
                sum(x.args[0] == cascade.ZLIB for x in read.call_args_list), 1
            )
            spend.assert_not_called()


class PublicEditions(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(TemporaryDirectory()))
        self.stack.enter_context(
            patch.object(ps, "INDEX", self.root / "no-gutenberg-index")
        )
        self.stack.enter_context(patch.object(ps, "ROOT", self.root / "public"))
        self.stack.enter_context(
            patch.object(classics, "CACHE", self.root / "originals")
        )
        ps.index.cache_clear()
        self.addCleanup(ps.index.cache_clear)

    def test_offline_index_still_finds_only_requested_editions(self):
        for q in (
            "山海经",
            "《山海經》 PDF",
            "佚名 山海经",
            "诗经",
            "楚辞 屈原等",
            "孙子兵法 孙武",
        ):
            b = ps.candidates(q)
            self.assertEqual(len(b), 1, q)
            self.assertLess(b[0]["number"], 0)
        for q in (
            "错作者 山海经",
            "山海经 英文",
            "山海经 译本",
            "诗经 第2版",
            "山海经 9787121140068",
            "山海经 徐霞客",
        ):
            self.assertFalse(ps.candidates(q), q)
        self.assertFalse(ps.candidates("山海经", {"catalog_id": -9999999}))

    def test_author_and_same_title_not_fuzzy_mapped(self):
        import gzip

        with gzip.open(ps.INDEX, "wt") as f:
            json.dump(
                [
                    [
                        23864,
                        "孫子兵法",
                        "Sunzi, active 6th century B.C.",
                        "zh",
                        "孙子兵法",
                    ],
                    [
                        999,
                        "孫子兵法",
                        "Sunzi, active 6th century B.C.",
                        "zh",
                        "孙子兵法",
                    ],
                    [123, "孫子兵法", "Another author", "zh", "孙子兵法"],
                ],
                f,
            )
        self.assertEqual(len(ps.candidates("孙子兵法")), 2)
        b = ps.candidates("孙子兵法 孙武")[0]
        self.assertEqual([v["number"] for v in ps.editions(b)], [b["number"], 23864])

    def test_book_after_confirm_prefers_file_over_platform_collection(self):
        rows = [
            dict(title="红楼梦（全二册）", author="曹雪芹", kind="store"),
            dict(title="红楼梦", author="曹雪芹", kind="store"),
            dict(title="红楼梦", author="另一作者", kind="store"),
        ]
        job = Job()
        prompt = choices.offer(
            job, "红楼孟", choices.preferred("红楼孟", "红楼梦", rows, False)
        )
        self.assertEqual([x["title"] for x in prompt["items"]], ["红楼梦", "红楼梦"])
        self.assertEqual(prompt["items"][0]["author"], "曹雪芹")
        self.assertEqual(prompt["items"][1]["author"], "另一作者")
        self.assertTrue(
            delivery.match(choices.bound_query("红楼孟", prompt["items"][0]), {})
        )

    def test_chosen_store_identity_uses_exact_open_edition(self):
        row = dict(title="山海经", author="佚名", kind="store")
        q = choices.bound_query("山海径 PDF", row)
        self.assertEqual(ps.candidates(q, row)[0]["display"], "山海经")
        self.assertFalse(ps.candidates(q, dict(row, author="不同的人")))
        self.assertFalse(ps.candidates(q, dict(row, title="另一本")))
        self.assertFalse(
            ps.candidates("山海经 英文", ps.item(ps.candidates(q, row)[0]))
        )

    def test_corrupt_original_or_missing_chapters_never_render(self):
        row = dict(title="作品", author="某人", id=-1000000)
        raw = json.dumps([dict(title="第一章", content=["完整句子。"])]).encode()
        row["poetry"] = dict(
            sha256=hashlib.sha256(raw).hexdigest(), parts=2, path="one.json"
        )
        with self.assertRaisesRegex(ValueError, "chapter count"):
            classics.decode(row, raw)
        with self.assertRaisesRegex(ValueError, "source changed"):
            classics.decode(row, b"<html>")
        row["poetry"]["parts"] = 1
        classics.CACHE.mkdir()
        path = classics.CACHE / row["poetry"]["sha256"]
        path.write_bytes(b"corrupt")
        with patch(
            "findall.public_files.read_url", side_effect=[b"wrong book", raw]
        ) as get:
            kind, doc, _ = classics.original(row, Job())
            self.assertEqual(kind, "poetry")
            self.assertEqual(get.call_count, 2)
            self.assertIn("Copyright", doc["chapters"][-1]["body"][-1])
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(classics.original(row, Job())[0], "poetry")
            self.assertEqual(get.call_count, 2)

    def test_public_worker_does_not_accept_other_titles_or_broken_packages(self):
        b = ps.candidates("诗经")[0]
        path = self.root / "book.epub"
        doc = dict(b, chapters=[dict(name="诗", body=["内容"])])
        edition.epub(doc, path)
        ps.verify_package(b["number"], path.read_bytes())
        with self.assertRaises(ValueError):
            ps.verify_package(ps.candidates("楚辞")[0]["number"], path.read_bytes())
        with self.assertRaises(ValueError):
            ps.verify_package(b["number"], path.read_bytes()[:550])

    def test_public_cache_rechecks_both_names_and_lengths(self):
        b = ps.candidates("诗经")[0]
        path = self.root / "book.epub"
        edition.epub(dict(b, chapters=[dict(name="诗", body=["内容"])]), path)
        pdf = b"%PDF-" + b"x" * 600 + b"%%EOF"
        data = pdf + path.read_bytes()
        header = json.dumps(
            dict(
                id=b["number"],
                cut=len(pdf),
                pages=3,
                digest=hashlib.sha256(data).hexdigest(),
            )
        ).encode()
        pair = ps.store(b["number"], header + b"\n" + data)
        self.assertTrue(ps.cached(b["number"]))
        manifest = ps.ROOT / f"{b['number']}.json"
        for altered in (
            dict(name="另一部作品.pdf"),
            dict(bytes=1),
            dict(format="EPUB"),
        ):
            manifest.write_text(json.dumps([dict(pair[0], **altered), pair[1]]))
            self.assertFalse(ps.cached(b["number"]))

    def test_catalogue_never_downloads_from_user_input(self):
        from findall.ops.open_worker import generate

        with patch("findall.public_files.read_url") as request:
            for forged in ("https://example.com/", True, -9999999):
                with self.assertRaises(ValueError):
                    generate(forged)
            request.assert_not_called()


class Continuation(unittest.TestCase):
    def test_duplicate_request_joins_same_job_but_cannot_change_terms(self):
        entered = Event()
        release = Event()
        calls = []

        def run(j, q):
            entered.set()
            release.wait(2)
            calls.append(q)
            j.finish(result("missing", ""))

        jobs = Jobs(SimpleNamespace(cascade=True, run=run))
        self.addCleanup(jobs.pool.shutdown)
        a = jobs.submit("书名", request_id="1" * 32)
        self.assertTrue(entered.wait(1))
        b = jobs.submit("书名", request_id="2" * 32)
        self.assertEqual(a["id"], b["id"])
        with self.assertRaises(ValueError):
            jobs.submit("书名", request_id="1" * 32, acquire=True)
        release.set()
        jobs.pool.shutdown()
        self.assertEqual(jobs.submit("书名", request_id="2" * 32)["id"], a["id"])
        self.assertEqual(calls, ["书名"])

    def test_different_public_sessions_never_share_job_by_query(self):
        jobs = Jobs(
            SimpleNamespace(
                cascade=None, run=lambda j, q: j.finish(result("missing", ""))
            )
        )
        self.addCleanup(jobs.pool.shutdown)
        a = jobs.submit("书名", request_id="1" * 32)
        self.assertEqual(a["id"], jobs.submit("书名", request_id="1" * 32)["id"])
        self.assertNotEqual(a["id"], jobs.submit("书名", request_id="2" * 32)["id"])
        with self.assertRaises(ValueError):
            jobs.submit("书名", request_id="untrusted")

    def test_metrics_exclude_titles_and_unverified_receipts(self):
        with TemporaryDirectory() as d:
            report = Quality(Path(d) / "quality.db")
            ledger = Ledger(Path(d) / "ledger.db", quality=report)
            job = Job()
            private = "私人书名 https://sensitive.invalid/?secret"
            job.emit("source", private, via="error", count=0)
            job.emit("source", "Z-Library", via="timeout", count=0)
            job.metrics["acquire_issue"] = private
            job.finish(result("retry", private))
            report.job(job)
            key = "/files/" + "a" * 64 + ".pdf"
            ticket = ledger.start(dict(path=key, channel="web"))["id"]
            ledger.mark(ticket, key, 200, 0, 91)
            self.assertFalse(ledger.confirm(dict(id=ticket, digest="a" * 64))["ok"])
            self.assertEqual(report.report()["transfer"], {"started_pdf": 1})
            ledger.mark(ticket, key, 200, 92, 199)
            for _ in range(2):
                ledger.confirm(dict(id=ticket, digest="a" * 64))
            self.assertEqual(report.report()["transfer"]["received_pdf"], 1)
            self.assertEqual(report.report()["Z-Library"], {"timeout": 1})
            self.assertNotIn(private.encode(), report.path.read_bytes())
