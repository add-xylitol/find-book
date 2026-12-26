"""Short title matching must preserve identity and keep quota behind selection."""

from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
from findall import acquire, cascade, choices, discovery
from findall.engine import Cache, result
from findall.tasks import Job


def row(name, by="分析师Boden", code="9787513196093", ext="EPUB"):
    return dict(
        name=name,
        authors=[by],
        isbn=code,
        language="Chinese",
        year="2025",
        extension=ext,
        url="trusted-result",
    )


class CatalogueTest(TestCase):
    def setUp(self):
        self.blank = result("empty", "")
        self.client = cascade.Cascade(SimpleNamespace(cache=Cache(":memory:")))
        self.addCleanup(self.client.engine.cache.db.close)
        self.addCleanup(self.client.pool.shutdown)

    def test_parallel_title_and_translator(self):
        t = "为什么精英都是时间控"
        plan = dict(title=t, author="桦泽紫苑", guessed=False)
        entry = row(
            t + " = 脳のパフォーマンスを最大まで引き出す 神・時間術",
            "[日] 桦泽紫苑 著",
            "9787540484705",
        )
        entry["authors"].append("郭勇 译")
        self.assertEqual(
            acquire.pick(plan, t + " 桦泽紫苑", [entry], self.blank), entry
        )
        self.assertFalse(
            acquire.pick(dict(plan, author="许征"), t + " 许征", [entry], self.blank)
        )
        self.assertTrue(cascade.select(cascade.ZLIB, [entry], plan, t, self.blank))
        self.assertIsNone(
            acquire.pick(plan, t + " EPUB", [dict(entry, extension="PDF")], self.blank)
        )
        self.assertTrue(
            acquire.pick(plan, t, [dict(entry, name=t + "＝日本語原名")], self.blank)
        )

    def test_space_colon_and_unknown_author_prompt_then_pick(self):
        title = "以日为鉴"
        a = row(title + " 衰退时代生存指南")
        b = row(title + ":衰退时代生存指南", ext="PDF")
        plan = dict(title=title, author="", guessed=True)
        for entries in ([a], [b], [a, b, row(title, by=title)]):
            prompt = acquire.disambiguate(Job(), plan, title, entries, self.blank)
            self.assertEqual(prompt["state"], "confirm")
            self.assertEqual(len(prompt["items"]), 1)
            item = prompt["items"][0]
            self.assertEqual(item["author"], "分析师Boden")
            self.assertFalse(item.get("files"))
            bound = choices.bound_query(title, item)
            self.assertEqual(
                acquire.pick(
                    dict(title=title, author=item["author"], guessed=False),
                    bound,
                    entries,
                    result("catalog", "", [item]),
                ),
                entries[0],
            )

    def test_derivative_or_another_subtitle_never_matches(self):
        plan = dict(title="以日为鉴", author="分析师Boden", guessed=False)
        for name in [
            "以史为鉴",
            "以日为鉴2",
            "以日为鉴 续集",
            "以日为鉴 第2部",
            "以日为鉴 读书笔记",
            "以日为鉴 解读",
            "以日为鉴：导读",
            "以日为鉴 = summary",
            "以日为鉴·外传",
        ]:
            self.assertIsNone(
                acquire.pick(plan, plan["title"], [row(name)], self.blank), name
            )
        t = "以日为鉴：衰退时代生存指南"
        self.assertIsNone(
            acquire.pick(dict(plan, title=t), t, [row("以日为鉴：另一篇")], self.blank)
        )

    def test_uncertainty_needs_selection_even_for_single_subtitle(self):
        job = Job()
        job.acquire = True
        job.emit("plan", "查书", title="某个新书名", author="", guessed=True)
        entry = row("某个新书名 一本书的副标题", "匿名甲")
        self.client.source = lambda s, q: (
            ([entry], "live") if s == cascade.ZLIB else ([], "limited")
        )
        with patch.object(self.client, "transfer") as charge:
            out = self.client.extend(job, "某个新书名", self.blank)
            self.assertEqual(out["state"], "confirm")
            charge.assert_not_called()

    def test_known_two_authors_and_exact_main_title(self):
        j = Job()
        options = discovery.homonyms(j, "为什么精英都是时间控", False)
        self.assertEqual({r["author"] for r in options["items"]}, {"桦泽紫苑", "许征"})
        self.assertTrue(all(not r.get("files") for r in options["items"]))
        self.assertIsNone(discovery.homonyms(j, "为什么精英都是时间控 桦泽紫苑", False))
