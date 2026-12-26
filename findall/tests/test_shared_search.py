"""End-to-end website jobs, a simulated library, and authenticated result transfer."""

import hashlib
import json
import time
import tempfile
import threading
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import requests
from findall import public_supply, server, pg_catalog, shared_search as shared
from findall.engine import Engine, result
from findall.tasks import Books, Jobs
from findall.ops import search_worker
from findall.broker import Broker


class Shared(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        token = "7" * 64
        digest = self.root / "digest"
        digest.write_text(hashlib.sha256(token.encode()).hexdigest())
        for module, attr, value in (
            (shared, "ROOT", self.root / "web"),
            (pg_catalog, "CACHE", self.root),
            (shared, "channel", Broker()),
            (public_supply, "DIGEST", digest),
        ):
            self.enterContext(patch.object(module, attr, value))
        self.engine = Engine()
        self.books = Books(self.engine, None, public=True)
        self.books.sources.get = lambda name, plan: ([], "live")
        self.jobs = Jobs(self.books, finder=shared.run)
        self.addCleanup(self.engine.cache.db.close)
        for pool in (
            self.books.sources.pool,
            self.books.sources.domestic,
            self.jobs.pool,
        ):
            self.addCleanup(pool.shutdown)
        http = self.enterContext(
            server.make_server(0, engine=self.engine, jobs=self.jobs)
        )
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.shutdown)
        self.host = "http://127.0.0.1:" + str(http.server_port)
        self.worker = search_worker.Worker(self.host + "/catalog/", token)
        self.addCleanup(self.worker.cloud.close)
        self.addCleanup(self.worker.library.close)
        self.payload = b"%PDF-1.5\n" + b"mock" * 820 + b"\n%%EOF"
        self.key = hashlib.sha256(self.payload).hexdigest() + ".pdf"
        self.src = self.root / self.key
        self.src.write_bytes(self.payload)
        self.download = result(
            "download",
            "个人书库",
            [
                dict(
                    title="越过群岛",
                    author="易遥",
                    source="我的书库",
                    kind="personal",
                    id="personal-1",
                    note="易遥 · 2020 · 个人阅读",
                    ref="https://example.invalid/secret",
                    files=[
                        dict(
                            path="/files/" + self.key,
                            format="PDF",
                            name="越过群岛.pdf",
                            bytes=len(self.payload),
                        )
                    ],
                )
            ],
        )

    def query(self, q, **kwargs):
        shared.channel.take(0)
        data = self.jobs.submit(q, **kwargs)
        first = self.worker.post("next")
        self.assertTrue(first)
        return data["id"], first

    def result(self, key):
        for _ in range(150):
            data = self.jobs.get(key)
            if data["status"] == "done":
                return data["result"]
            time.sleep(0.01)
        self.fail("no result")

    def finish(self, task, answer):
        with (
            patch.object(self.worker, "lookup", return_value=answer),
            patch.object(search_worker, "file_path", return_value=self.src),
        ):
            self.worker.process(task)

    def test_verified_download_cached_without_user_session(self):
        key, task = self.query("越过群岛")
        self.assertEqual(task["query"], "越过群岛")
        self.finish(task, self.download)
        ans = self.result(key)
        self.assertEqual(ans["state"], "download", ans)
        self.assertNotRegex(
            json.dumps(ans, ensure_ascii=False), r"secret|个人|personal-1|我的书库"
        )
        url = self.host + ans["items"][0]["files"][0]["path"]
        self.assertEqual(requests.get(url).content, self.payload)
        self.assertEqual(
            requests.get(url, headers={"Range": "bytes=1-8"}).content, self.payload[1:9]
        )
        with patch.object(shared.channel, "ask", side_effect=AssertionError):
            second = self.result(self.jobs.submit("越过群岛")["id"])
        self.assertEqual(second["items"], ans["items"])
        output = shared.resolve(self.key)[0]
        output.write_bytes(b"broken")
        self.assertEqual(requests.get(url).status_code, 404)
        self.assertIsNone(shared.cached("越过群岛"))

    def test_route_intercepts_metadata_only_and_rebinds_selected_choice(self):
        key, task = self.query("真需求")
        token = "f" * 32 + ".0"
        self.finish(
            task,
            result(
                "confirm",
                "请确认",
                [
                    dict(
                        title="越过群岛",
                        author="易遥",
                        choice=token,
                        ref="https://example.invalid/hidden",
                    )
                ],
                intent="author",
            ),
        )
        ans = self.result(key)
        choice = ans["items"][0]["choice"]
        self.assertEqual(choice, key + ".0")
        self.assertNotIn(token, json.dumps(ans))
        self.assertNotIn("hidden", json.dumps(ans))
        with self.assertRaises(LookupError):
            self.jobs.submit("不同作品", choice=choice)
        key, t = self.query("真需求", choice=choice)
        self.assertEqual(t["choice"], token)
        self.assertEqual(t["query"], "真需求")
        self.finish(t, self.download)
        self.assertEqual(self.result(key)["state"], "download")
        self.assertIsNone(shared.cached("真需求"))

    def test_worker_offline_not_missing_or_login(self):
        data = self.result(self.jobs.submit("真需求")["id"])
        self.assertEqual((data["state"], data["reason"]), ("retry", "offline"))
        self.assertNotIn("登录", data["message"])

    def test_invalid_upload_never_creates_a_download(self):
        key, task = self.query("越过群岛")
        info = search_worker.summary(self.download)
        ticket = task["ticket"]
        self.worker.post("progress", ticket, {"files": info["items"][0]["files"]})
        raw = self.root / "invalid"
        raw.write_bytes(b"x" * len(self.payload))
        with self.assertRaises((ValueError, requests.RequestException)):
            self.worker.post("file", ticket, file=raw, key=self.key)
        self.assertIsNone(shared.resolve(self.key))
        self.worker.post("done", ticket, info)
        self.assertEqual(self.result(key)["state"], "retry")
        self.assertIsNone(shared.resolve(self.key))

    def test_unreceived_task_reissued_before_library_submit(self):
        from concurrent.futures import ThreadPoolExecutor

        shared.channel.take(0)
        with ThreadPoolExecutor(1) as pool:
            response = pool.submit(
                shared.channel.ask,
                b"same request",
                3,
                context={"a": 1},
                ack_timeout=0.18,
            )
            lost = shared.channel.take(1)
            renewed = shared.channel.take(1)
            self.assertTrue(lost and renewed)
            self.assertEqual(lost[32:], renewed[32:])
            self.assertNotEqual(lost[:32], renewed[:32])
            self.assertIsNone(shared.channel.active(lost[:32].decode()))
            ticket = renewed[:32].decode()
            self.assertEqual(shared.channel.active(ticket), {"a": 1})
            self.assertFalse(shared.channel.take(0.25))
            self.assertTrue(shared.channel.finish(ticket, "ok"))
            self.assertEqual(response.result(), "ok")

    def test_worker_only_and_no_unrequested_files(self):
        for a in ("next", "progress", "file", "done"):
            self.assertEqual(
                requests.post(
                    self.host + "/catalog/search-" + a, data=b"{}"
                ).status_code,
                404,
            )
        with self.assertRaises((ValueError, requests.RequestException)):
            self.worker.post("file", "a" * 32, file=self.src, key=self.key)
        self.assertIsNone(shared.resolve(self.key))
        self.assertEqual(
            requests.get(self.host + "/files/" + self.key).status_code, 404
        )

    def test_duplicate_upload_at_capacity_reuses_verified_bytes(self):
        from io import BytesIO

        with patch.object(shared, "LIMIT", len(self.payload)):
            shared.receive(BytesIO(self.payload), self.key, len(self.payload))
            path = shared.ROOT / self.key
            stamp = path.stat().st_ino
            shared.receive(BytesIO(self.payload), self.key, len(self.payload))
            self.assertEqual(stamp, path.stat().st_ino)
            with self.assertRaises(ValueError):
                shared.receive(
                    BytesIO(self.payload[:-1] + b"x"), self.key, len(self.payload)
                )
            self.assertEqual(path.read_bytes(), self.payload)
