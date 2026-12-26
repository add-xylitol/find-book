"""Exercise the runtime policy without fetching a real edition or touching a home library."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from findall import live, delivery, shared_search, public_supply, file_store, shelf
from findall.engine import Cache
from findall.ops import search_worker
from findall.tasks import Job


class LiveBook(TestCase):
    def setUp(self):
        self.enterContext(patch.object(live, "ROLE", "web"))
        self.enterContext(patch.object(live, "_slots", {}))
        self.addCleanup(lambda: [fp.close() for _, fp, _ in live._slots.values()])
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(live, "TRANSIT", self.temp))
        self.enterContext(patch.object(shared_search, "ROOT", self.temp / "old"))
        self.data = b"%PDF-" + bytes(range(256)) * 2048
        self.key = hashlib.sha256(self.data).hexdigest() + ".pdf"

    def test_always_query_even_if_old_db_is_populated(self):
        cache = Cache(":memory:")
        fetch = Mock(side_effect=["old", "fresh", "new"])
        with patch.object(live, "ROLE", ""):
            cache.get("query", fetch)
        self.assertEqual(cache.get("query", fetch), ("fresh", "live"))
        self.assertEqual(cache.get("query", fetch), ("new", "live"))
        self.assertEqual(cache.db.execute("select data from cache").fetchone()[0], '"old"')
        self.assertFalse(shelf.manifest())
        self.assertIsNone(file_store.lookup("query"))
        self.assertIsNone(public_supply.cached(11))
        self.assertIsNone(delivery.cached_edition({}, self.temp))
        cache.db.close()

    def test_validated_volatile_upload_and_parallel_ranges(self):
        raw, key = self.data, self.key
        files = [dict(format="PDF", path="/files/" + key, bytes=len(raw))]
        item = dict(files=files, title="example")
        def worker(task, **args):
            ctx = args["context"]
            ctx["buffers"][key] = shared_search.receive(BytesIO(raw), key, len(raw))
            ctx["wanted"][key] = len(raw)
            return dict(state="download", items=[item])
        with patch.object(shared_search.channel, "ask", side_effect=worker) as ask:
            for _ in range(2):
                ans = shared_search.search(Job(), "example", cache_key="example")
                self.assertEqual(ans["state"], "download")
            self.assertEqual(ask.call_count, 2)
        self.assertFalse(shared_search.ROOT.exists())
        self.assertEqual(len(live._slots), 1)

        def get(offset):
            h = Mock(path="/files/" + key, command="GET", transfers=None,
                     headers={"Range":f"bytes={offset}-{offset + 132000}"}, wfile=BytesIO())
            delivery.serve(h)
            h.send_response.assert_called_once_with(206)
            self.assertEqual(h.wfile.getvalue(), raw[offset:offset+132001])
        with ThreadPoolExecutor(5) as pool:
            list(pool.map(get, [5, 200000, 300123, 2300, 0]*3))
        _, held = live.lease(key)
        with held, patch("findall.live.time.monotonic", return_value=float("inf")):
            live.sweep()
            h = Mock(path="/files/" + key)
            delivery.serve(h)
            self.assertEqual(h.send_data.call_args.args[-1], 410)
            held.seek(0)
            self.assertEqual(held.read(), raw)
        self.assertFalse(live._slots)

    def test_failure_releases_pending_file_and_refuses_over_capacity(self):
        with self.assertRaises(ValueError):
            shared_search.receive(BytesIO(self.data[:-1]), self.key, len(self.data))
        with self.assertRaises(ValueError):
            shared_search.receive(BytesIO(self.data[:-1]+b"x"), self.key, len(self.data))
        buf = shared_search.receive(BytesIO(self.data), self.key, len(self.data))
        def failed(task, **args):
            args["context"]["buffers"][self.key] = buf
            return None
        with patch.object(shared_search.channel, "ask", side_effect=failed):
            self.assertEqual(shared_search.search(Job(), "example")["state"], "retry")
        self.assertTrue(buf.closed)
        with patch.object(live, "MAX_BYTES", len(self.data)):
            with self.assertRaises(OSError):
                live.generated([("pdf",self.data), ("epub",b"second")], "example", 10)
        self.assertFalse(live._slots)

    def test_throttled_chapter_does_not_restart_book(self):
        from findall import chinese_books as cn
        from findall.waterfall import Limited
        with patch.object(cn, "_chapter", side_effect=["abc", Limited(), "def"]) as get, \
                patch.object(cn.time, "sleep") as wait, patch.object(cn,"_next_request",0):
            text=cn.pages({"parts":[["first",1,""],["second",2,""]]})
            self.assertEqual(text,{"1":"abc","2":"def"})
            self.assertEqual([c.args[0] for c in get.call_args_list],[1,2,2])
            self.assertGreater(wait.call_args.args[0],2)

    def test_mini_cleanup_failed_and_orphaned(self):
        live.ROLE = "mini"
        job = Job()
        with self.assertRaises(RuntimeError), live.task(job):
            (live.current()/"artifact").write_bytes(self.data)
            raise RuntimeError()
        self.assertFalse(live.workspace(job.id).exists())
        with live.task(job):
            job.answer = dict(state="download")
        self.assertTrue(live.workspace(job.id).exists())
        with patch("findall.live.time.time", return_value=float("inf")):
            live.sweep()
        self.assertFalse(live.workspace(job.id).exists())
        with self.assertRaises(ValueError):
            live.discard("../other")

    def test_mini_bridge_cleans_success_and_failed_upload(self):
        for failure in (False, True):
            live.ROLE = "mini"
            job = Job()
            with live.task(job):
                files = live.current()/"out"
                files.mkdir()
                (files/self.key).write_bytes(self.data)
                job.answer = dict(state="download")
            live.ROLE = "worker"
            worker = search_worker.Worker("https://example.invalid/", "x")
            def lookup(task):
                worker.local_id = job.id
                return job.answer
            answer = dict(state="download", items=[dict(files=[
                dict(path="/files/"+self.key, bytes=len(self.data), format="PDF")])])
            def post(action, *args, **kw):
                if action == "progress":
                    return {"needed":[self.key]}
                if action == "file":
                    self.assertEqual(kw["file"].read_bytes(), self.data)
                    if failure:
                        raise OSError()
                if action == "done":
                    self.assertEqual(args[1]["state"], "retry" if failure else "download")
            with patch.object(worker, "lookup", lookup), patch.object(worker, "post", post), \
                    patch.object(search_worker, "summary", return_value=answer):
                worker.process({"ticket":"0"*32})
            self.assertFalse(live.workspace(job.id).exists())
