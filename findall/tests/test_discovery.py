"""Exercise the same intake for guest and personal book requests without network access."""

from concurrent.futures import ThreadPoolExecutor
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from findall import choices, discovery as d, online, intent_relay as relay, delivery
from findall.tasks import Job, Books
from findall.engine import Engine


def hint(kind, title="", author="", **extra):
    return dict(
        title=title, author=author, original="", uncertain=True, intent=kind, **extra
    )


class DiscoveryTests(TestCase):
    def setUp(self):
        self.engine = Engine()
        self.books = Books(self.engine, None, public=True)
        self.books.sources.get = Mock(return_value=([], "live"))
        self.addCleanup(self.books.sources.pool.shutdown)
        self.addCleanup(self.books.sources.domestic.shutdown)
        self.addCleanup(self.engine.cache.db.close)

    def query(self, q, plan=None, selected=None):
        if plan is not None:
            self.books.interpret = lambda text, meta: plan
        job = Job()
        job.selected = selected
        self.books.run(job, q)
        return job

    def test_public_known_title_survives_empty_live_results(self):
        for title, writer in [
            ("金锁记", "张爱玲"),
            ("第一炉香", "张爱玲"),
            ("我与地坛", "史铁生"),
        ]:
            for q in [title, f"《{title}》 {writer}", f"请帮我找一本《{title}》EPUB"]:
                answer = self.query(
                    q, hint("title", title, writer)
                ).answer
                self.assertEqual(answer["state"], "missing", q)
                self.assertIn(writer, answer["message"])
                self.assertTrue(answer["catalogOnly"])
                self.assertFalse(answer["items"])

    def test_never_guess_a_conflicting_writer_or_edition(self):
        for query in ["《金锁记》 余华", "金锁记 2015 年版", "金锁记 英文版"]:
            self.assertIsNone(d.exact_work(query))

    def test_natural_request_does_not_swallow_title_or_format(self):
        from findall import sources

        for q in [
            "帮我找一本《金字塔原理》EPUB",
            "麻烦帮我搜一下《金字塔原理》 PDF",
            "请帮忙找本《金字塔原理》",
        ]:
            self.assertEqual(delivery.requested_name(q), "金字塔原理")
        self.assertEqual(sources.title_only("《金锁记》 张爱玲"), "金锁记")
        self.assertEqual(sources.title_only("张爱玲的《金锁记》"), "金锁记")
        self.assertEqual(
            delivery.requested_name("《找不到工作的时候》"), "找不到工作的时候"
        )
        self.assertEqual(
            delivery.requested_name("《金锁记》 张爱玲 第一版", "张爱玲"),
            "金锁记张爱玲第一版",
        )
        self.assertEqual(choices.clean_author("【美】某某某著 / 李小梅译"), "某某某")
        self.assertEqual(choices.clean_author("张三 / 李四"), "张三 / 李四")

    def test_author_and_aliases_survive_model_failure(self):
        self.books.interpret = Mock(side_effect=TimeoutError)
        for q in (
            "刘慈欣",
            "刘慈欣的小说",
            "大刘",
            "作者：刘慈欣",
            "刘慈新",
            "刘慈欣 EPUB",
            "劉慈欣",
            "Cixin Liu",
        ):
            job = self.query(q)
            ans = job.answer
            self.assertEqual(ans["state"], "confirm", q)
            self.assertEqual(ans["writer"], "刘慈欣")
            self.assertEqual(ans["items"][0]["title"], "三体三部曲")
            self.assertIn("流浪地球", [x["title"] for x in ans["items"]])
            self.assertLessEqual(len(ans["items"]), 10)
            self.assertFalse(any(x.get("files") for x in ans["items"]))
            self.assertFalse(any(x["stage"] == "acquire" for x in job.events))
        self.assertIn("EPUB", choices.bound_query("刘慈欣 EPUB", ans["items"][0]))

    def test_ready_book_or_exact_title_takes_precedence(self):
        self.books.interpret = Mock(side_effect=AssertionError)
        with patch(
            "findall.public_supply.fetch",
            return_value={"state": "download", "items": [], "message": ""},
        ):
            for q in (
                "三体",
                "3T",
                "三体2 刘慈欣",
                "黑暗森林",
                "鲁迅 呐喊",
                "红楼梦",
                "9787121140068",
            ):
                self.query(q)
        self.books.interpret.assert_not_called()

    def test_any_author_can_come_from_live_search(self):
        rows = [
            dict(title="望海", author="[中]某某甲", kind="store", source="微信读书"),
            dict(title="某某甲的研究", author="他人", kind="store", source="微信读书"),
        ]
        self.books.sources.get = Mock(return_value=(rows, "live"))
        prompt = self.query("某某甲写了什么", hint("author", author="某某甲")).answer
        self.assertEqual([x["title"] for x in prompt["items"]], ["望海"])
        plan = self.books.sources.get.call_args.args[1]
        self.assertTrue(plan["by_author"])
        self.assertTrue(online.eligible(plan, rows[0]))
        self.assertFalse(online.eligible(plan, rows[1]))
        self.assertFalse(online.eligible(dict(plan, by_author=False), rows[0]))

    def test_no_quota_when_clue_or_author_in_private_mode(self):
        self.books.public = False
        self.books.cascade = Mock()
        self.books.interpret = lambda q, meta: hint("author", author="刘慈欣")
        with (
            patch("findall.shelf.manifest", return_value=[]),
            patch("findall.file_store.lookup", return_value=None),
        ):
            job = Job()
            job.acquire = True
            self.books.run(job, "刘慈欣")
            self.assertEqual(job.answer["state"], "confirm")
            self.books.cascade.warm.assert_not_called()
            self.books.cascade.extend.assert_not_called()

    def test_clue_requires_confirmation_then_keeps_constraint(self):
        q = "有个人从地球发信号给外星人 EPUB"
        plan = hint("clue", "三体", "刘慈欣")
        prompt = self.query(q, plan).answer
        self.assertEqual(prompt["state"], "confirm")
        self.assertEqual(prompt["items"][0]["title"], "三体三部曲")
        self.books.interpret = Mock(side_effect=AssertionError)
        child = self.query(q, selected=prompt["items"][0])
        self.assertEqual(child.answer["state"], "missing")
        self.assertEqual(child.answer["requested"], "EPUB")
        self.books.interpret.assert_not_called()
        self.assertEqual(
            self.query("我忘了", hint("unknown")).answer["state"], "clarify"
        )
        self.assertEqual(
            self.query("有个角色真的很特别", hint("clue")).answer["state"], "clarify"
        )

    def test_partial_title_and_constrained_inputs(self):
        self.assertEqual(
            self.query("只记得书名有球状闪", hint("clue")).answer["items"][0]["title"],
            "球状闪电",
        )
        for q in (
            "刘慈欣 影印",
            "刘慈欣 第3版",
            "刘慈欣 9787121140068",
            "刘慈欣 纸质版",
        ):
            self.assertIsNone(
                d.resolved(self.books, Job(), q, hint("author", author="刘慈欣"))
            )
        self.assertIsNone(
            d.resolved(self.books, Job(), "《雪人》", hint("author", author="刘慈欣"))
        )

    def test_named_section_does_not_wait_for_the_model(self):
        self.books.interpret = Mock(side_effect=TimeoutError)
        c = next(v for v in d.CONTENTS if v["title"] == "朝花夕拾")
        files = [
            dict(format=k, path="/files/" + c[k] + "." + k.lower())
            for k in ("PDF", "EPUB")
        ]
        catalog = {c["catalog_id"]: (c["title"], c["author"], "zh", c["title"])}
        with (
            patch("findall.public_supply.index", return_value=(catalog, {})),
            patch("findall.public_supply.cached", return_value=files),
        ):
            for q in (
                "鲁迅的藤野先生",
                "帮我找鲁迅写的《藤野先生》",
                "藤野先生 鲁迅 PDF",
            ):
                answer = self.query(q).answer
                self.assertEqual(answer["state"], "confirm", q)
                self.assertEqual(answer["intent"], "section")
                self.assertIn("第 39 页", answer["items"][0]["note"])
                self.assertEqual(answer["items"][0]["title"], "朝花夕拾")
            self.books.interpret.assert_not_called()
            for q in (
                "周作人的藤野先生",
                "鲁迅的藤野先生单行本",
                "鲁迅的藤野先生评注",
            ):
                self.assertIsNone(d.named_section(Job(), q, False), q)
            # Both builds have identical pagination. Never mix two editions.
            other = c["other_editions"][0]
            files[0]["path"] = "/files/" + other["PDF"] + ".pdf"
            self.assertIsNone(d.named_section(Job(), "鲁迅的藤野先生", False))
            files[1]["path"] = "/files/" + other["EPUB"] + ".epub"
            self.assertEqual(self.query("鲁迅的藤野先生").answer["intent"], "section")
            self.books.interpret.assert_not_called()

    def test_section_match_depends_on_the_verified_files(self):
        q = "有闰土的那篇故事"
        plan = hint("clue", "故乡", "鲁迅")
        c = d.CONTENTS[0]
        files = [
            dict(format=k, path="/files/" + c[k] + "." + k.lower())
            for k in ("PDF", "EPUB")
        ]
        with patch.object(delivery, "cached_edition", return_value=files):
            answer = self.query(q, plan).answer
            self.assertEqual(answer["intent"], "section")
            self.assertIn("第 50 页", answer["items"][0]["note"])
            self.assertEqual(answer["items"][0]["title"], "呐喊")
            self.assertIsNone(d.inside(Job(), q, "故乡", "别人", False))
            files[0]["path"] = "/files/wrong.pdf"
            self.assertIsNone(d.inside(Job(), q, "故乡", "鲁迅", False))

    def test_model_cannot_choose_publication_id_or_file(self):
        plan = relay.clean(
            hint(
                "author",
                author="刘慈欣",
                catalog_id=-42,
                files=["/test"],
                url="file://abc",
            )
        )
        self.assertFalse({"catalog_id", "files", "url"} & set(plan))
        with self.assertRaises(ValueError):
            relay.clean(hint("clue", "https://example.org"))
        with self.assertRaises(ValueError):
            relay.clean(hint("download"))

    def test_public_model_uses_separate_ticket_cache_and_limits(self):
        with patch.object(relay, "channel", relay.Broker()) as broker:
            broker.take(0.001)
            parse = relay.resolver(self.engine)
            with ThreadPoolExecutor(1) as pool:
                stats = {}
                task = pool.submit(parse, "一个独特的查询", stats)
                packet = broker.take(1)
                self.assertEqual(packet[32:].decode(), "一个独特的查询")
                data = json.dumps(
                    {"plan": hint("clue", "三体", "刘慈欣"), "tokens": 720}
                ).encode()
                self.assertFalse(broker.finish("f" * 32, data))
                self.assertTrue(broker.finish(packet[:32].decode(), data))
                self.assertEqual(task.result(timeout=1)["title"], "三体")
                self.assertEqual(stats["tokens"], 720)
                stats = {}
                self.assertEqual(parse("一个独特的查询", stats)["author"], "刘慈欣")
                self.assertEqual(stats["understanding"], "cache")
                self.assertNotIn("tokens", stats)
            budget = relay.Budget()
            for _ in range(20):
                self.assertTrue(budget.allow())
            self.assertFalse(budget.allow())

    def test_alias_and_clarification_without_live_model(self):
        self.books.interpret = Mock(side_effect=TimeoutError)
        self.assertEqual(self.query("大刘").answer["writer"], "刘慈欣")
        self.books.interpret.assert_not_called()
        self.assertEqual(
            self.query("记不清了", hint("unknown")).answer["state"], "clarify"
        )

    def test_clocked_out_model_is_not_an_exhaustive_miss(self):
        self.books.interpret = Mock(side_effect=TimeoutError)
        job = self.query("有一个没记住名字的少年在园里玩")
        self.assertEqual(job.answer["state"], "retry")
        self.assertTrue(job.answer["hintIssue"])
        self.assertFalse(job.answer["items"])

    def test_existing_title_in_author_question_wins(self):
        j = self.query("谁写的许三观卖血记", hint("author", author="余华"))
        self.assertEqual([x["title"] for x in j.answer["items"]], ["许三观卖血记"])
        self.assertEqual(j.answer["items"][0]["author"], "余华")
