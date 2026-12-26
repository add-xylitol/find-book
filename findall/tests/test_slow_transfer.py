"""A large, healthy transfer can last longer than the old fixed deadline."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import json
import subprocess
import time

from findall import archive_files, recovery, shared_search
from findall.ops import book_client as cli, search_worker
from findall.tasks import Job

LINK = "https://z-library.sk/book/abc456/fixture"
ROW = dict(name="A book", extension="PDF", url=LINK)
DATA = b"%PDF-" + b"0" * 1024
HIT = dict(id="abc456", url=LINK, name="A book")


class SlowTransfer(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.now = 0
        self.enterContext(
            patch.object(
                cli, "time", SimpleNamespace(monotonic=lambda: self.now, time=time.time)
            )
        )
        self.enterContext(patch.object(cli.Path, "home", return_value=self.root))
        self.process = self.enterContext(patch.object(cli.subprocess, "Popen"))
        self.proc = self.process.return_value
        self.proc.returncode = 0
        self.proc.poll.return_value = None
        self.history = self.enterContext(patch.object(cli.subprocess, "run"))
        self.history.return_value = SimpleNamespace(
            returncode=0, stdout=json.dumps({"items": [HIT]}).encode()
        )

    def fetch(self, **opts):
        return cli.fetch("A book", LINK, "PDF", recent=[ROW], **opts)

    def write(self, until, *, advance=True):
        def tick(*args, **kwargs):
            if self.proc.kill.called:
                return (b"", b"")
            self.now += 5
            if advance or self.now == 5:
                path = Path(self.process.call_args.kwargs["cwd"]) / "test.pdf"
                path.write_bytes(DATA + b"x" * self.now)
            if self.now < until:
                raise subprocess.TimeoutExpired("client", 1)
            return (b"", b"")

        self.proc.communicate.side_effect = tick

    def test_growing_file_survives_130_seconds_and_reuses_exact_history(self):
        self.write(130)
        report = Mock()
        answer = self.fetch(progress=report)
        self.assertEqual(answer["status"], "live")
        self.assertEqual(len(answer["data"]), len(DATA) + 130)
        self.assertEqual(
            self.process.call_args.args[0][1:4], ["history", "--download", "abc456"]
        )
        self.process.assert_called_once()
        self.assertGreater(report.call_count, 2)
        self.assertGreaterEqual(cli.MAX_BYTES, 130953967)
        self.assertEqual(cli.MAX_BYTES, shared_search.MAX_FILE)

    def test_stalled_transfer_is_killed_and_uncertain_download_not_spent_again(self):
        self.history.return_value.stdout = b'{"items":[]}'
        self.write(120, advance=False)
        self.assertEqual(self.fetch()["status"], "stalled")
        self.assertLess(self.now, 65)
        self.proc.kill.assert_called_once()
        self.assertEqual(self.fetch()["status"], "stalled")
        self.process.assert_called_once()

    def test_same_name_different_id_never_replayed(self):
        self.history.return_value.stdout = json.dumps(
            {"items": [dict(HIT, id="bad")]}
        ).encode()
        self.write(10)
        self.assertEqual(self.fetch()["status"], "live")
        self.assertEqual(self.process.call_args.args[0][1:3], ["download", "abc456"])

    def test_oversize_does_not_go_to_validation(self):
        self.write(50)
        with patch.object(cli, "MAX_BYTES", 600):
            self.assertEqual(self.fetch()["status"], "too_large")
        self.proc.kill.assert_called_once()

    def test_trickle_has_an_absolute_limit(self):
        self.write(1200)
        self.assertEqual(self.fetch()["status"], "timeout")
        self.assertLess(self.now, 590)
        self.proc.kill.assert_called_once()

    def test_closed_error_vocabulary_and_progress(self):
        for code in ("stalled", "too_large", "upload_failed"):
            self.assertEqual(
                search_worker.summary(recovery.retry(code))["reason"], code
            )
        job = Job()
        for n in range(1, 4001):
            job.received(32768 * n)
        updates = [e for e in job.events if e["stage"] == "receiving"]
        self.assertLess(len(updates), 80)
        self.assertGreater(updates[-1]["received"], 125_000_000)
        self.assertLessEqual(len(json.dumps(updates)), 12000)

    def test_bad_size_not_mistaken_for_wrong_book(self):
        res = SimpleNamespace(status_code=200, headers={"Content-Length": "181000001"})
        with self.assertRaisesRegex(archive_files.Failure, "too_large"):
            archive_files.read(res, 90, archive_files.MAX_SIZE)

    def test_claimed_offline_worker_expires_without_requeue(self):
        from concurrent.futures import ThreadPoolExecutor
        from findall.broker import Broker

        broker = Broker()
        broker.take(0)
        with ThreadPoolExecutor(1) as pool:
            broker.take(0)
            result = pool.submit(
                broker.ask, b"lookup", 1, context={}, ack_timeout=0.3, idle_timeout=0.08
            )
            uid = broker.take(0.4)[:32].decode()
            self.assertEqual(broker.active(uid), {})
            self.assertIsNone(result.result(0.45))
            self.assertIsNone(broker.active(uid))
            self.assertEqual(broker.take(0), b"")

    def test_live_archive_has_room_for_large_files_at_350_kb_per_second(self):
        from findall.cascade import Cascade

        c = Cascade(None)
        self.addCleanup(c.pool.shutdown)
        job = Job()
        with patch.object(
            archive_files, "fetch", return_value={"status": "live"}
        ) as get:
            c.transfer_archive({}, job)
        self.assertGreater(get.call_args.args[1] - job.start, 181_000_000 / 350_000)
        self.assertLess(get.call_args.args[1] - job.start, 600)

    def test_slow_client_still_growing_at_five_minutes(self):
        self.write(330)
        self.assertEqual(self.fetch()["status"], "live")

    def test_worker_transient_progress_failure_does_not_restart_or_lose_work(self):
        import requests

        worker = search_worker.Worker("https://example.invalid/", "fake")
        self.addCleanup(worker.cloud.close)
        self.addCleanup(worker.library.close)
        ok = Mock(status_code=200, content=b"{}")
        ok.json.return_value = {"ok": True}
        with patch.object(
            worker.cloud, "post", side_effect=[requests.ConnectionError(), ok]
        ) as call:
            worker.post("progress", "a" * 32, {"phase": "receiving", "received": 5000})
        self.assertEqual(call.call_count, 2)
        self.assertEqual(call.call_args_list[0], call.call_args_list[1])

    def test_verified_author_choice_is_marked_only_for_matching_file(self):
        from findall import acquire, file_store
        from findall.engine import result

        job = Job()
        book = "远山"
        candidates = [
            dict(ROW, name=book, authors=[by], url=link, language="Chinese")
            for by, link in [("甲作者", LINK), ("乙作者", "different")]
        ]

        def in_store(q):
            if "甲作者" in q:
                return {"title": book, "ref": LINK, "files": [{"format": "PDF"}]}

        with patch.object(file_store, "lookup", side_effect=in_store):
            prompt = acquire.disambiguate(
                job,
                dict(title=book, author="", guessed=False),
                book,
                candidates,
                result("empty", ""),
            )
        self.assertEqual(prompt["state"], "confirm")
        self.assertEqual(
            {b["author"] for b in prompt["items"] if b.get("ready")}, {"甲作者"}
        )
