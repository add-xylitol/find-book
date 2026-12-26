import time
from unittest import TestCase
from unittest.mock import patch
from findall import choices
from findall.engine import Engine, result
from findall.tasks import Job, Books, Jobs


class ChoiceTests(TestCase):
    def setUp(self):
        self.engine = Engine()
        self.books = Books(self.engine, None, public=True)
        self.jobs = Jobs(self.books)
        self.addCleanup(self.engine.cache.db.close)
        self.addCleanup(self.books.sources.domestic.shutdown)
        self.addCleanup(self.books.sources.pool.shutdown)
        self.addCleanup(self.jobs.pool.shutdown)
        self.books.sources.get = lambda name, p: (
            [
                dict(title="雪人", author=x, kind="store", source="微信读书")
                for x in ("尤·奈斯博", "雷蒙·布力格")
            ]
            if p["title"] == "雪人"
            else [],
            "live",
        )

    def submit(self, q, **data):
        snap = self.jobs.submit(q, **data)
        for _ in range(120):
            if snap["status"] == "done":
                return snap
            time.sleep(0.01)
            snap = self.jobs.get(snap["id"])
        self.fail("job unfinished")

    def test_separate_authors_and_no_private_acquisition(self):
        with (
            patch("findall.agent.invoke", side_effect=AssertionError),
            patch("findall.shelf.match", side_effect=AssertionError),
        ):
            prompt = self.submit("雪人 EPUB", acquire=True)
            self.assertEqual(prompt["result"]["state"], "confirm")
            self.assertFalse(any(x["stage"] == "acquire" for x in prompt["events"]))
            self.assertEqual(len(prompt["result"]["items"]), 2)
            for x in prompt["result"]["items"]:
                snap = self.submit("雪人 EPUB", choice=x["choice"], acquire=True)
                self.assertEqual(snap["result"]["state"], "missing")
                self.assertEqual(snap["result"]["items"], [])
                self.assertIn("EPUB", snap["result"]["message"])
                self.assertFalse(self.jobs.jobs[snap["id"]].acquire)
                self.assertEqual(
                    next(y["author"] for y in snap["events"] if y["stage"] == "plan"),
                    x["author"],
                )

    def test_bad_reference_expiry_and_query_binding(self):
        prompt = self.submit("雪人")
        token = prompt["result"]["items"][0]["choice"]
        for bad in (False, [], {}, "", "https://example.test", token[:-1] + "9"):
            with self.assertRaises(ValueError):
                self.jobs.submit("雪人", choice=bad)
        with self.assertRaises(LookupError):
            self.jobs.submit("雪人 PDF", choice=token)
        self.jobs.jobs[prompt["id"]].start -= 1801
        with self.assertRaises(LookupError):
            self.jobs.submit("雪人", choice=token)

    def test_typos_require_explicit_confirmation(self):
        for q in ["红楼孟", "红梦楼", "红梦", "红楼梦梦", "《红楼孟》 EPUB"]:
            r = self.submit(q)["result"]
            self.assertEqual(r["state"], "confirm", q)
            self.assertEqual(r["items"][0]["title"], "红楼梦")
            self.assertNotIn("files", r["items"][0])
        self.assertEqual(self.submit("QQX未见抄本554")["result"]["state"], "missing")

    def test_shelf_is_not_a_specific_isbn(self):
        own = dict(title="暗时间", author="刘未鹏", year="2011", isbn="")
        with patch("findall.shelf.manifest", return_value=[own]):
            rows = choices.suggestions(self.engine, "暗时见 PDF", True)
        items = choices.offer(Job(), "暗时见 PDF", rows, True)["items"]
        self.assertEqual(len(items), 4)
        self.assertIn("书号未核实", items[0]["note"])
        self.assertIn("2011年", choices.bound_query("暗时见 PDF", items[0]))
        for x in items[1:]:
            self.assertIn(x["isbn"], choices.bound_query("暗时见 PDF", x))

    def test_restrictions_and_missing_edition(self):
        for q in (
            "红楼孟 第4版",
            "红楼孟 2023年",
            "红楼孟 纸书",
            "红楼孟 译本",
            "红楼孟 9787121140068",
        ):
            self.assertFalse(choices.suggestions(self.engine, q))
        job = Job()
        job.emit("source", "来源", via="timeout", count=0)
        r = choices.terminal(
            job,
            "A PDF",
            result("candidate", "", items=[{"ref": "https://example.org"}]),
        )
        self.assertIn("暂时不可用", r["message"])
        self.assertEqual(r["state"], "missing")
        self.assertFalse(r["items"])
