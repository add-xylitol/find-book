"""Public and owner routes should both work without leaking owner data."""

import gzip
import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from findall import online, public_supply as ps, series
from findall.engine import Engine
from findall.tasks import Books, Job


class Lookup(TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        index = Path(td.name) / "catalog.gz"
        with gzip.open(index, "wt", encoding="utf8") as f:
            json.dump([[25271, "朝花夕拾", "Lu, Xun, 1881-1936", "zh", "朝花夕拾"]], f)
        m = patch.object(ps, "INDEX", index)
        m.start()
        self.addCleanup(m.stop)
        ps.index.cache_clear()
        self.addCleanup(ps.index.cache_clear)
        self.books = Books(Engine(), None, public=True)
        self.books.sources.get = lambda name, p: ([], "live")
        self.addCleanup(self.books.engine.cache.db.close)
        self.addCleanup(self.books.sources.domestic.shutdown)
        self.addCleanup(self.books.sources.pool.shutdown)

    def run_query(self, q, selected=None):
        j = Job()
        j.selected = selected
        self.books.run(j, q)
        return j.answer

    def test_series_has_parts_without_exposing_owner(self):
        with patch("findall.file_store.lookup", side_effect=AssertionError):
            for q in ["三体", "三体全集", "三体 刘慈欣 PDF", "刘慈欣 三体", "三體"]:
                a = self.run_query(q)
                self.assertEqual(a["state"], "missing", q)
                self.assertEqual(a["reading"]["author"], "刘慈欣")
                self.assertEqual(len(a["parts"]), 3)
                self.assertFalse(a["items"])
            for q in ["黑暗森林", "三体2", "三体Ⅱ"]:
                a = self.run_query(q)
                self.assertIn("黑暗森林", a["reading"]["title"])
                self.assertEqual(a["parts"], [])

    def test_series_respects_qualifiers(self):
        for q in [
            "三体 张三",
            "三体 纪念版",
            "三体 9787121511165",
            "三体 英文版",
            "三体 单行本",
            "三体：续集",
        ]:
            self.assertIsNone(series.find(q), q)

    def test_directory_check(self):
        record = dict(
            note="刘慈欣 · 2008",
            files=[
                dict(format="PDF", path="f.pdf"),
                dict(format="EPUB", path="f.epub"),
            ],
        )
        with (
            patch("findall.file_store.lookup", return_value=record),
            patch.object(series, "toc") as toc,
        ):
            toc.return_value = ["三体", "三体ii黑暗森林"]
            self.assertIsNone(series.match("三体3"))
            toc.return_value.append("三体iii死神永生")
            a = series.match("三体3 EPUB")
            self.assertTrue(a["collection"])
            self.assertEqual(a["files"][0]["name"], "三体三部曲.epub")
            self.assertIn("死神永生", a["note"])
            record["note"] = "不同作者"
            self.assertIsNone(series.match("三体"))

    def test_series_typos_require_confirmation(self):
        for q in ["死亡永生", "三休"]:
            a = self.run_query(q)
            self.assertEqual(a["state"], "confirm")
            self.assertEqual(a["items"][0]["author"], "刘慈欣")
            b = self.run_query(q, a["items"][0])
            self.assertIn("reading", b)
            self.assertFalse(b["items"])

    def test_set_names_but_not_derivative_works(self):
        p = dict(title="平凡的世界", author="")
        r = dict(title="平凡的世界（全三册）", source="微信读书", author="路遥")
        self.assertTrue(online.eligible(p, r))
        self.assertFalse(online.eligible(dict(p, author="其他人"), r))
        self.assertFalse(
            online.eligible(p, dict(r, title="平凡的世界：开局和田润叶离婚"))
        )
        self.assertTrue(
            online.collection_of("明朝那些事儿全集（增补版·共九册）", "明朝那些事儿")
        )

    def test_typo_selection_returns_public_files(self):
        files = [dict(format=f) for f in ["EPUB", "PDF"]]
        with patch.object(ps, "cached", return_value=files):
            a = self.run_query("朝花夕捨 PDF")
            self.assertEqual(a["state"], "confirm")
            self.assertEqual(a["items"][0]["author"], "鲁迅")
            b = self.run_query("朝花夕捨 PDF", a["items"][0])
            self.assertEqual(b["state"], "download")
            self.assertEqual(b["items"][0]["files"][0]["format"], "PDF")
            self.assertEqual(self.run_query("鲁迅 朝花夕拾")["state"], "download")
            self.assertFalse(ps.candidates("孔子 朝花夕拾"))
            self.assertFalse(ps.candidates("朝花夕拾 英文版"))


class SupplyTests(TestCase):
    def setUp(self):
        self.s = ps.Supply()
        m = patch.object(ps, "cached", return_value=None)
        m.start()
        self.addCleanup(m.stop)

    def test_reissue_after_lost_poll_and_reject_old_upload(self):
        self.s.poll(0)
        files = [dict(format="PDF"), dict(format="EPUB")]
        with (
            ThreadPoolExecutor(2) as pool,
            patch.object(ps, "store", return_value=files) as store,
        ):
            f = pool.submit(self.s.get, 7406, 2)
            first = self.s.poll(1)
            with self.s.lock:
                self.s.pending[7406]["sent"] -= 7
            new = self.s.poll(0)
            self.assertNotEqual(first["ticket"], new["ticket"])
            self.assertFalse(self.s.complete(first["ticket"], b"ignored"))
            self.assertTrue(self.s.complete(new["ticket"], b"payload"))
            self.assertFalse(self.s.complete(new["ticket"], b"duplicate"))
            self.assertEqual(f.result(), (files, "live"))
            store.assert_called_once_with(7406, b"payload")

    def test_coalesced_short_wait_does_not_cancel_long_wait(self):
        self.s.poll(0)
        with (
            ThreadPoolExecutor(1) as pool,
            patch.object(ps, "store", return_value=["complete"]),
        ):
            f = pool.submit(self.s.get, 7406, 2)
            task = self.s.poll(1)
            self.assertEqual(self.s.get(7406, 0), (None, "timeout"))
            self.assertFalse(self.s.poll(0))
            self.assertTrue(self.s.complete(task["ticket"], b"complete"))
            self.assertEqual(f.result(), (["complete"], "live"))

    def test_offline_failed_and_backoff(self):
        self.assertEqual(self.s.get(7406, 0), (None, "offline"))
        self.s.poll(0)
        with ThreadPoolExecutor(1) as pool:
            f = pool.submit(self.s.get, 7406, 2)
            t = self.s.poll(1)
            self.assertTrue(self.s.complete(t["ticket"], b"failed"))
            self.assertEqual(f.result(), (None, "error"))
            self.assertEqual(self.s.get(7406, 0), (None, "busy"))

    def test_upload_corruption(self):
        pdf = b"%PDF-" + b"x" * 600 + b"%%EOF"
        epub = b"PK\x03\x04" + b"y" * 600
        head = json.dumps(
            dict(id=7406, cut=len(pdf), pages=2, digest="0" * 64)
        ).encode()
        with self.assertRaisesRegex(ValueError, "digest"):
            ps.store(7406, head + b"\n" + pdf + epub)
