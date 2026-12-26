"""No network, credentials or server-side acquisition needed."""

import hashlib
import io
import json
import tarfile
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from findall import chinese_books as cn, kanseki, public_supply as ps, shared_search
from findall.engine import result
from findall.tasks import Jobs


class PublicTexts(TestCase):
    def test_author_and_edition(self):
        b = ps.candidates("萧红的《呼兰河传》 EPUB")
        self.assertEqual(len(b), 1)
        self.assertEqual(b, ps.candidates("呼蘭河傳 蕭紅"))
        self.assertEqual(ps.item(b[0])["source"], cn.WIKI)
        for q in (
            "呼兰河传 英文版",
            "鲁迅 呼兰河传",
            "呼兰河传 纪念版",
            "呼兰河传 9787121140068",
            "呼兰河传 影印",
        ):
            self.assertFalse(ps.candidates(q), q)
        a = ps.candidates("山海经")
        self.assertEqual(len(a), 1)
        self.assertTrue(a[0]["classic"])
        self.assertEqual(ps.candidates("郭璞 山海经")[0]["author"], "郭璞")
        self.assertEqual(ps.candidates("山海经"), a)
        self.assertIn(
            kanseki.PROVIDER,
            [b.get("cn_source") for b in ps.editions(ps.candidates("东京梦华录")[0])],
        )

    def test_live_chapters_are_fetched_per_book_and_verified(self):
        refs = {}
        for b in cn.CATALOG.values():
            if b["cn_source"] == cn.WIKI:
                for _, rev, digest in b["parts"]:
                    self.assertEqual(refs.setdefault(rev, digest), digest)
                    self.assertRegex(digest, r"^[a-f0-9]{64}$")
        book = ps.candidates("呼兰河传")[0]
        self.assertEqual(len(book["parts"]), 8)
        with patch.object(cn, "_chapter", side_effect=str) as fetch, patch.object(cn.time, "sleep"), patch.object(cn,"_next_request",0):
            pages = cn.pages(book)
            self.assertEqual(cn.pages(book), pages)
            self.assertEqual(fetch.call_count, 16)
        book = dict(book, parts=[(n, rev, hashlib.sha256(str(rev).encode()).hexdigest())
                                 for n, rev, _ in book["parts"]])
        doc = cn.document(book, pages)
        self.assertEqual(len(doc["chapters"]), 9)
        self.assertIn("creativecommons.org", "".join(doc["chapters"][-1]["body"]))
        d = pages.copy()
        key = str(book["parts"][3][1])
        d[key] += "x"
        with self.assertRaises(ValueError):
            cn.document(book, d)
        del d[key]
        with self.assertRaises(ValueError):
            cn.document(book, d)

    def test_title_disagreement_requires_evidence_in_all_volumes(self):
        b = dict(traditional="春江雜記", by="李明達")
        chapters = [
            dict(name="提要", body=["春江雜記，李明達撰"]),
            dict(name="卷一", body=["春江雜記卷一 明 李明達撰"]),
            dict(name="卷二", body=["春江雜記卷二 明 李明達撰"]),
        ]
        self.assertTrue(kanseki.corroborate(b, "春江日記", chapters))
        self.assertFalse(kanseki.corroborate(b, "春水日記", chapters))
        for wrong in [
            "春江日記卷二 明 李明達撰",
            "春江雜記卷三 明 李明達撰",
            "春江雜記卷二 明 陳明達撰",
        ]:
            chapters[-1]["body"] = [wrong]
            self.assertFalse(kanseki.corroborate(b, "春江日記", chapters))

    def test_incomplete_or_misattributed_volumes(self):
        b = ps.candidates("匡谬正俗")[0]
        repo = b["repo"]
        title = b["traditional"]
        hdr = f"#+TITLE: {title} / WYG\n"
        volume = (
            f"#+TITLE: {title}\n#+PROPERTY: ID {repo}\n#+PROPERTY: BASEEDITION WYG\n<pb:{repo}_WYG_0>\n"
            + "甲乙丙丁" * 300
        )

        def pack(inc=True, body=volume, extra=None):
            target = io.BytesIO()
            with tarfile.open(
                fileobj=target,
                mode="w:gz",
                format=tarfile.PAX_FORMAT,
                pax_headers={"comment": "a" * 40},
            ) as out:
                entries = {
                    "Readme.org": hdr
                    + f"[[file:{repo}_000.txt][卷首]]\n[[file:{repo}_001.txt][卷一]]",
                    repo + "_000.txt": volume,
                }
                if inc:
                    entries[repo + "_001.txt"] = body
                if extra:
                    entries[extra] = volume
                for name, text in entries.items():
                    buf = text.encode()
                    t = tarfile.TarInfo(repo + "-master/" + name)
                    t.size = len(buf)
                    out.addfile(t, io.BytesIO(buf))
            return target.getvalue()

        self.assertEqual(len(kanseki.parse(b, pack())["chapters"]), 3)
        for raw in (
            pack(False),
            pack(body=volume.replace("WYG", "SBCK")),
            pack(body=volume.replace(repo, "KR1j0008")),
            pack(extra="../bad.txt"),
            pack()[:28],
        ):
            with self.assertRaises(ValueError):
                kanseki.parse(b, raw)


class SharedDemand(TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp)
        self.enterContext(patch.object(shared_search, "ROOT", self.root))
        body = b"%PDF-" + b"a" * 999 + b"%%EOF"
        key = hashlib.sha256(body).hexdigest() + ".pdf"
        self.path = self.root / key
        self.path.write_bytes(body)
        f = dict(name="测试.pdf", format="PDF", path="/files/" + key, bytes=len(body))
        (self.root / (key + ".json")).write_text(json.dumps(f))
        self.ready = result("download", "", [dict(files=[f])])
        self.block = threading.Event()
        self.calls = []

        def finder(books, job, q):
            self.calls.append(q)
            self.block.wait(8)
            job.finish(self.ready if q != "missing" else result("missing", ""))

        self.jobs = Jobs(
            SimpleNamespace(cascade=None),
            finder=finder,
            reusable=shared_search.reusable,
        )
        self.addCleanup(self.jobs.pool.shutdown)
        self.addCleanup(self.block.set)

    def test_100_identical_requests_and_distinct_formats(self):
        def submit(i):
            return self.jobs.submit("测试 EPUB", request_id=f"{i:032x}")["id"]

        with ThreadPoolExecutor(20) as pool:
            ids = set(pool.map(submit, range(100)))
        self.assertEqual(len(ids), 1)
        self.assertEqual(len(self.jobs.jobs), 1)
        self.assertEqual(len(self.jobs.jobs[next(iter(ids))].requests), 100)
        self.assertNotIn(self.jobs.submit("测试 PDF")["id"], ids)
        with self.assertRaises(ValueError):
            self.jobs.submit("其他", request_id=f"{4:032x}")
        self.block.set()
        self.jobs.pool.shutdown()
        self.assertEqual(self.calls.count("测试 EPUB"), 1)
        self.assertIn(submit(101), ids)

    def test_no_negative_or_broken_cache(self):
        self.block.set()
        for query in ("missing", "测试 PDF"):
            row = self.jobs.submit(query)
            self.jobs.pool.submit(lambda: None).result()
            for _ in range(100):
                if self.jobs.get(row["id"])["status"] == "done":
                    break
                threading.Event().wait(0.01)
            self.assertEqual(self.jobs.get(row["id"])["status"], "done")
            self.path.unlink(missing_ok=True)
            self.assertNotEqual(row["id"], self.jobs.submit(query)["id"])


class ColdEditions(TestCase):
    def test_evict_only_cold_generated_unshared_pairs(self):
        import os

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(ps, "ROOT", root))
        keep = root / "keep.txt"
        keep.write_text("unrelated")

        def cache(n, seed, old):
            files = []
            for ext in ("pdf", "epub"):
                key = seed * 64 + "." + ext
                (root / key).write_bytes(b"0" * 4000)
                info = dict(path="/files/" + key)
                (root / (key + ".json")).write_text(json.dumps(info))
                files.append(info)
                if old:
                    os.utime(root / key, (100, 100))
                    os.utime(root / (key + ".json"), (100, 100))
            index = root / (str(n) + ".json")
            index.write_text(json.dumps(files))
            if old:
                os.utime(index, (100, 100))
            return index

        old = cache(-5167138, "a", True)
        hot = cache(-5007931, "b", False)
        legacy = cache(1234, "c", True)
        duplicate = cache(2345, "a", True)
        self.enterContext(
            patch.object(
                ps, "CACHE_LIMIT", sum(p.stat().st_size for p in root.iterdir())
            )
        )
        with self.assertRaises(OSError):
            ps.reserve(55, 1000)
        self.assertTrue(old.exists())
        duplicate.unlink()
        with self.assertRaises(OSError):
            ps.reserve(55, 50000)
        self.assertTrue(old.exists())
        ps.reserve(55, 1000)
        self.assertFalse(old.exists())
        self.assertFalse((root / ("a" * 64 + ".pdf")).exists())
        self.assertTrue(hot.exists() and keep.exists() and legacy.exists())


class DatedTexts(TestCase):
    def test_titles_and_scope(self):
        hits = ps.candidates("民法典 PDF")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits, ps.candidates("中华人民共和国民法典"))
        self.assertIn("2020-05-28", hits[0]["display"])
        self.assertEqual(hits[0]["articles"], 1260)
        self.assertFalse(ps.candidates("民法典 2025年版"))
        self.assertFalse(ps.candidates("公司法 解读"))
        self.assertTrue(
            all(
                b["issued"] <= cn.STATUTES["date"]
                and b["ref"].startswith("https://flk.npc.gov.cn/detail?id=")
                for b in cn.STATUTES["entries"]
            )
        )
        example = "第一章 总则\n第一千二百六十条 样本文字"
        with patch.object(cn, "_law_text", return_value=example):
            doc = cn.law_document(dict(hits[0], sha256=hashlib.sha256(example.encode()).hexdigest()))
        self.assertTrue(
            any("第一千二百六十条" in l for l in doc["chapters"][-1]["body"])
        )
        with patch.object(cn, "_law_text", return_value=example), self.assertRaises(ValueError):
            cn.law_document(dict(hits[0], sha256="0" * 64))
