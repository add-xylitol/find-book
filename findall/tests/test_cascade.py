"""Exercise the private extension without any external service or personal files."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from findall import cascade, shelf
from findall.engine import Cache
from findall.ops import book_client
from findall.tasks import Job


class CascadeTest(unittest.TestCase):
    def setUp(self):
        self.plan = dict(title="暗时间", author="刘未鹏")
        self.row = dict(name="暗时间", authors=["刘未鹏"], extension="PDF",
                        isbn="9787121432408", url="https://z-library.sk/book/123/book")
        self.ans = dict(items=[],state="empty")
        cache=Cache(":memory:")
        self.addCleanup(cache.db.close)
        self.sources=cascade.Cascade(SimpleNamespace(cache=cache))
        self.addCleanup(self.sources.pool.shutdown)

    def test_filter(self):
        def hits(q, **kw):
            row=dict(self.row,**kw)
            return cascade.select(cascade.ZLIB,[row,row],self.plan,q,self.ans)
        self.assertEqual(len(hits("暗时间 PDF")),1)
        self.assertFalse(hits("暗时间 EPUB"))
        self.assertFalse(hits("暗时间", name="暗时间续集"))
        self.assertFalse(hits("暗时间 刘未鹏",authors=["同名书作者"]))
        self.assertFalse(hits("暗时间 9787121511165"))
        self.assertFalse(hits("暗时间 中文版",language="English"))
        self.assertFalse(hits("暗时间 第2版"))
        self.ans["items"]=[{"isbn":"9787121432408"}]
        self.assertEqual(len(hits("暗时间 2022年第2版")),1)
        self.assertFalse(hits("暗时间 2022年第2版",isbn="9787121511165"))

    def test_surname(self):
        plan = dict(title="货币金融学",author="弗雷德里克·米什金")
        raw = [dict(self.row,name=plan["title"],authors=["钱水土"])]
        self.assertFalse(cascade.select(cascade.ZLIB,raw,plan,"货币金融学 米什金",self.ans))

    def test_client(self):
        for q in ["", "--help", "a\nb", "x"*181]:
            self.assertFalse(book_client.valid(q))
        for url in ["https://example.org/book/123/title", "http://z-library.sk/book/123/title", "bad"]:
            self.assertFalse(book_client.clean([dict(self.row,url=url)]))
        with patch("subprocess.run", return_value=SimpleNamespace(returncode=1,stderr=b"login required")):
            self.assertEqual(book_client.search("书",Path(__file__))["status"],"login")

    def test_relay(self):
        relay=self.sources.relay
        self.assertEqual(relay.request("书")["status"], "offline")
        self.assertFalse(relay.complete({"id":"missing"}))
        relay.poll(0)
        with ThreadPoolExecutor(1) as pool:
            f=pool.submit(relay.request,"暗时间",2)
            task=relay.poll(1)
            self.assertEqual(task["q"],"暗时间")
            body=dict(id=task["id"],status="live",rows=[dict(self.row,extra="unused")])
            self.assertTrue(relay.complete(body))
            self.assertFalse(relay.complete(body))
            self.assertNotIn("extra",f.result()["rows"][0])

    def test_limited_is_not_cached_as_empty(self):
        c=self.sources
        response=Mock(status_code=429,headers={"Retry-After":"300"})
        with patch('findall.cascade.requests.get') as get:
            get.return_value.__enter__.return_value=response
            self.assertEqual(c.source(cascade.ANNA,"书")[1],"limited")
            self.assertEqual(c.source(cascade.ANNA,"书")[1],"cooldown")
            self.assertEqual(get.call_count,1)
        c.cool.clear()
        with patch.object(c,"public",return_value=dict(status="live",rows=[self.row])):
            self.assertEqual(c.source(cascade.ANNA,"书")[1],"live")
            self.assertEqual(c.source(cascade.ANNA,"书")[1],"cache")

    def test_sources_keep_separate_results(self):
        job=Job()
        job.emit("plan","查找",**self.plan)
        def src(name,title):
            if name == cascade.ZLIB:
                return [self.row],"paired"
            return [],"limited"
        with patch.object(self.sources,"source",src):
            out=self.sources.extend(job,"暗时间",self.ans)
        self.assertEqual(out["state"],"candidate")
        self.assertNotIn("files",out["items"][0])
        self.assertEqual(len([e for e in job.events if e["stage"]=="source"]),3)
        with patch.object(self.sources,"source") as fn:
            for state in ("download","invalid","conflict"):
                self.sources.extend(Job(),"书",dict(state=state))
            fn.assert_not_called()

    def test_anna_and_libgen(self):
        page='<div><a href="/md5/'+'a'*32+'">暗时间</a><span>PDF</span></div>'
        self.assertEqual(cascade.parse_public(cascade.ANNA,page)[0]["name"], "暗时间")
        cells=['<a href="edition.php?id=112">暗时间</a>',"刘未鹏","","2022","zh","","","epub",""]
        page="<table><tr>"+"".join("<td>"+c+"</td>" for c in cells)+"</tr></table>"
        self.assertEqual(cascade.parse_public(cascade.LIBGEN,page)[0]["extension"],"EPUB")
        with self.assertRaises(ValueError):
            cascade.parse_public(cascade.ANNA,'<title>just a moment</title>')

    def test_alternate_and_tamper(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            path=root/(hashlib.sha256(b"ok").hexdigest()+".pdf")
            path.write_bytes(b"ok")
            item=dict(title="Hyperion",author="Dan Simmons",names=["Hyperion"],lang="en",year="1990",
                      files=[dict(path="/files/"+path.name,format="PDF",bytes=2,name="Hyperion.pdf")])
            (root/"manifest.json").write_text(json.dumps([item]))
            self.assertTrue(shelf.match("Hyperion",root))
            self.assertTrue(shelf.match("Hyperion 1990年",root))
            self.assertFalse(shelf.match("Hyperion 1999年",root))
            self.assertFalse(shelf.match("海伯利安",root))
            self.assertTrue(shelf.alternative("海伯利安 丹西蒙斯",root))
            for q in ["海伯利安 刘慈欣","海伯利安 中文版","海伯利安 影印","海伯利安 第3版","海伯利安 EPUB"]:
                self.assertFalse(shelf.alternative(q,root),q)
            path.write_bytes(b"corrupt")
            self.assertFalse(shelf.resolve(path.name,root))
            self.assertFalse(shelf.match("Hyperion",root))
