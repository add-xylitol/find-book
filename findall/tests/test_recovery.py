"""Fault injection runs offline and must never consume an account quota."""

import errno
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import BadZipFile

from findall import choices, open_catalog, public_supply as ps, waterfall
from findall import delivery, discovery, public_files
from findall.engine import Engine, result
from findall.tasks import Books, Job, Jobs
from findall.quality import Quality
from findall.ops import open_worker


class Sources(TestCase):
    def test_provider_exception_and_broken_zip_do_not_block_third_route(self):
        job = Job()
        bad = Mock(side_effect=RuntimeError("upstream response with private data"))
        unused = Mock()

        def inspect(data):
            if data == b"partial":
                raise BadZipFile()
            return data

        out = waterfall.first_verified(
            job,
            [
                ("A", bad),
                ("B", lambda _: b"partial"),
                ("C", lambda _: b"file"),
                ("D", unused),
            ],
            inspect,
        )
        self.assertEqual(out, b"file")
        unused.assert_not_called()
        signals = [e for e in job.events if e["stage"] == "source"]
        self.assertEqual([e["via"] for e in signals], ["error", "error", "live"])
        self.assertEqual(signals[1]["reason"], "invalid_file")
        self.assertNotIn("private data", str(job.events))

    def test_all_limited_or_invalid_keep_the_actual_reason(self):
        for exc, expected in (
            (waterfall.Limited(), "limited"),
            (ValueError(), "invalid_file"),
        ):
            get = Mock(return_value=b"invalid")
            validate = Mock(side_effect=exc)
            if expected == "limited":
                get.side_effect = exc
            with self.assertRaises(ValueError) as caught:
                waterfall.first_verified(Job(), [("A", get), ("B", get)], validate)
            self.assertEqual(caught.exception.reason, expected)

    def test_worker_reports_only_a_bounded_status(self):
        for error, reason in (
            (OSError(errno.ENOSPC, "private path"), b"storage"),
            (ValueError("private response"), b"invalid_file"),
            (waterfall.Limited(), b"limited"),
            (TimeoutError(), b"timeout"),
            (RuntimeError("private message"), b"error"),
        ):
            with patch.object(open_worker, "generate", side_effect=error) as generate:
                self.assertEqual(open_worker.prepare(1), b"failed:" + reason)
                generate.assert_called_once()

    def test_queue_receives_reason_and_rejects_stale_or_duplicate_worker(self):
        with (
            patch.object(ps, "cached", return_value=None),
            ThreadPoolExecutor(1) as pool,
        ):
            for reason in ("limited", "invalid_file", "timeout", "storage", "error"):
                s = ps.Supply()
                s.poll(0)
                wait = pool.submit(s.get, 7406, 2)
                task = s.poll(1)
                self.assertFalse(s.complete("stale", b"failed:timeout"))
                self.assertTrue(
                    s.complete(task["ticket"], b"failed:" + reason.encode())
                )
                self.assertFalse(s.complete(task["ticket"], b"failed:timeout"))
                self.assertEqual(wait.result(), (None, reason))
                self.assertEqual(s.get(7406, 0), (None, reason))
                self.assertTrue(s.queue.empty())

    def test_quarantine_bad_packet_and_do_not_retry_the_same_upload(self):
        s = ps.Supply()
        with (
            patch.object(ps, "cached", return_value=None),
            ThreadPoolExecutor(1) as pool,
        ):
            s.poll(0)
            wait = pool.submit(s.get, 7406, 2)
            task = s.poll(1)
            self.assertTrue(s.complete(task["ticket"], b"broken"))
            self.assertEqual(wait.result(), (None, "invalid_file"))


class Recovery(TestCase):
    def setUp(self):
        self.books = Books(Engine(), None, public=True)
        self.addCleanup(self.books.engine.cache.db.close)
        self.addCleanup(self.books.sources.domestic.shutdown)
        self.addCleanup(self.books.sources.pool.shutdown)
        self.books.sources.get = Mock(return_value=([], "live"))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(ps, "ROOT", self.root / "public"))
        self.enterContext(patch.object(delivery, "CACHE", self.root / "library"))

    def query(self, q):
        j = Job()
        self.books.run(j, q)
        return j

    def test_empty_catalogue_and_broken_catalogue_are_distinct(self):
        q = "微光之岸某某手稿"
        self.assertEqual(self.query(q).answer["state"], "missing")
        self.books.sources.get.side_effect = TimeoutError("internal host")
        failed = self.query(q).answer
        self.assertEqual((failed["state"], failed["reason"]), ("retry", "catalog"))
        self.assertNotIn("internal host", str(failed))
        self.assertFalse(failed["items"])

    def test_author_lookup_down_does_not_ask_for_more_from_reader(self):
        self.books.interpret = lambda *_: dict(intent="author", author="某某乙")
        self.books.sources.get.side_effect = TimeoutError()
        self.assertEqual(self.query("某某乙写了哪些书").answer["state"], "retry")
        self.assertEqual(self.query("刘慈欣").answer["state"], "confirm")

    def test_known_homonyms_precede_a_single_guess_or_a_single_cached_copy(self):
        self.books.interpret = Mock(
            return_value=dict(intent="clue", title="雪人", author="尤·奈斯博")
        )
        self.books.sources.get.side_effect = TimeoutError()
        for q in ("雪人", "《雪人》 EPUB", "帮我找雪人"):
            result = self.query(q).answer
            self.assertEqual(result["state"], "confirm")
            self.assertEqual(
                {v["author"] for v in result["items"]}, {"尤·奈斯博", "雷蒙·布力格"}
            )
        self.books.interpret.assert_not_called()
        self.books.sources.get.assert_not_called()
        self.assertIsNone(discovery.homonyms(Job(), "雪人 尤·奈斯博", False))
        self.assertIsNone(discovery.homonyms(Job(), "雪人 英文版", False))
        self.books.public = False
        self.books.cascade = Mock()
        with (
            patch("findall.shelf.match") as shelf,
            patch("findall.file_store.lookup", return_value=None),
        ):
            self.assertEqual(self.query("雪人").answer["state"], "confirm")
            shelf.assert_not_called()
            self.books.cascade.extend.assert_not_called()

    def test_clear_reason_after_success_and_aggregate_recovered_jobs(self):
        j = Job()
        j.metrics["public_issue"] = "limited"
        j.emit("source", "中文公开原文", count=0, via="limited")
        j.finish(result("download", "", [dict(files=[dict(format="EPUB")])]))
        self.assertEqual(j.answer["state"], "download")
        quality = Quality(self.root / "q.sqlite")
        quality.job(j)
        self.assertEqual(quality.report()["recovered"], {"download": 1})

    def test_mandatory_failure_is_not_overwritten_by_a_store_record(self):
        for issue in (
            "busy",
            "offline",
            "timeout",
            "storage",
            "limited",
            "invalid_file",
        ):
            with patch.object(ps.supply, "get", return_value=(None, issue)):
                answer = self.query("Human and Machine Consciousness").answer
            self.assertEqual((answer["state"], answer["reason"]), ("retry", issue))
            self.assertFalse(answer["items"])
            self.assertNotIn("未找到", answer["message"])
            self.assertNotIn("http", answer["message"])

    def test_failed_file_does_not_trigger_hint_retry_instead(self):
        j = Job()
        j.metrics.update(acquire_issue="invalid_file", fallback="TimeoutError")
        r = choices.terminal(j, "输入", result("empty", ""))
        self.assertEqual(r["reason"], "invalid_file")
        self.assertNotIn("hintIssue", r)

    def test_cached_equivalent_precedes_offline_worker_and_last_resort_lookup(self):
        first = ps.book(-2000107)
        second = dict(first, number=80001234)
        files = [{"format": "PDF"}]
        for personal in (False, True):
            j = Job()
            with (
                patch.object(ps, "candidates", return_value=[first]),
                patch.object(ps, "editions", return_value=[first, second]),
                patch.object(
                    ps,
                    "cached",
                    side_effect=lambda n: files if n == second["number"] else None,
                ),
                patch.object(ps.supply, "get", return_value=(None, "offline")) as get,
                patch.object(
                    delivery,
                    "cached_edition",
                    side_effect=lambda b, root: files if b == second else None,
                ),
                patch.object(
                    delivery,
                    "prepared",
                    side_effect=lambda b, *args: (
                        files if b == second else self.fail("network before cache")
                    ),
                ),
            ):
                if personal:
                    ans = public_files.direct("测试", j, result("empty", ""))
                else:
                    ans = open_catalog.finish(j, "测试", result("empty", ""))
                self.assertEqual(ans["state"], "download")
                get.assert_not_called()

    def test_explicit_section_never_switches_to_an_unaudited_pagination(self):
        first = ps.book(-2000107)
        second = dict(first, number=80001234)
        j = Job()
        j.selected = dict(section="测试", catalog_id=first["number"])
        with (
            patch.object(ps, "candidates", return_value=[first]),
            patch.object(ps, "editions", return_value=[first, second]),
            patch.object(
                ps,
                "cached",
                side_effect=lambda n: (
                    [dict(format="PDF")] if n == second["number"] else None
                ),
            ),
            patch.object(ps.supply, "get", return_value=(None, "error")),
        ):
            self.assertEqual(
                open_catalog.finish(j, "测试", result("empty", ""))["state"], "retry"
            )

    def test_no_silent_change_of_format_or_wrong_author(self):
        q = "Human and Machine Consciousness EPUB"
        self.books.interpret = Mock(side_effect=TimeoutError)
        with patch.object(ps.supply, "get") as get:
            ans = self.query(q).answer
            self.assertEqual(ans["state"], "missing")
            self.assertEqual(ans["tryFormat"], "PDF")
            get.assert_not_called()
            self.books.interpret.assert_not_called()
        self.assertNotIn("tryFormat", self.query(q + " Jane Doe").answer)

    def test_missing_and_empty_download_never_claim_success(self):
        j = Job()
        j.finish(result("download", "ok", [dict(title="empty")]))
        self.assertEqual(j.answer["state"], "retry")
        self.assertFalse(j.answer["items"])

    def test_broken_hint_cache_is_bypassed_and_repaired(self):
        cache = self.books.engine.cache
        with cache.db:
            cache.db.execute("INSERT INTO cache VALUES ('bad',1e20,'{')")
        fresh = Mock(return_value=["correct"])
        self.assertEqual(cache.get("bad", fresh), (["correct"], "live"))
        self.assertEqual(cache.get("bad", fresh), (["correct"], "cache"))
        fresh.assert_called_once()

    def test_lost_worker_never_leaves_a_permanently_running_search(self):
        executor = Mock(cascade=None)
        executor.run.side_effect = RuntimeError("sensitive error")
        jobs = Jobs(executor)
        entry = jobs.submit("一本书")
        jobs.pool.shutdown()
        snap = jobs.get(entry["id"])
        self.assertEqual(snap["status"], "done")
        self.assertEqual(snap["result"]["reason"], "interrupted")
        self.assertNotIn("sensitive", str(snap))

    def test_restart_never_turns_a_private_replay_into_a_new_acquisition(self):
        owner = Mock()
        owner.run.side_effect = lambda job, q: job.finish(result("missing", ""))
        jobs = Jobs(owner)
        self.addCleanup(jobs.pool.shutdown)
        request = dict(q="某书", request_id="7" * 32, acquire=True)
        first = jobs.submit(**request)
        self.assertEqual(first["id"], jobs.submit(**request, resume_only=True)["id"])
        jobs.pool.shutdown()
        restarted = Jobs(owner)
        self.addCleanup(restarted.pool.shutdown)
        with self.assertRaises(LookupError):
            restarted.submit(**request, resume_only=True)
        owner.run.assert_called_once()

    def test_confirmed_page_is_rechecked_when_the_reader_clicks(self):
        c = discovery.CONTENTS[0]
        files = [
            dict(format=k, path="/files/" + c[k] + "." + k.lower())
            for k in ("PDF", "EPUB")
        ]
        with patch.object(delivery, "cached_edition", return_value=files):
            prompt = self.query("鲁迅的故乡").answer
            j = Job()
            j.selected = prompt["items"][0]
            files[0]["path"] = "/files/changed.pdf"
            self.books.run(j, "鲁迅的故乡")
            self.assertEqual(j.answer["reason"], "invalid_file")
            self.assertFalse(j.answer["items"])
