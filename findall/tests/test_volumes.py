"""Offline regressions for series, binding a volume and getting an actual file."""

from unittest import TestCase
from unittest.mock import Mock, patch
from findall import acquire, cascade, choices, discovery, file_store, intent_relay
from findall.engine import Engine, result
from findall.tasks import Job, Books

FIRST = "哈利·波特与魔法石"
SECOND = "哈利·波特与密室"
AUTHOR = "J.K.罗琳"


class Discovery(TestCase):
    def setUp(self):
        engine = Engine()
        self.books = Books(engine, None, public=True)
        self.books.interpret = Mock(return_value={})
        self.books.sources.get = Mock(return_value=([], "live"))
        self.addCleanup(self.books.sources.pool.shutdown)
        self.addCleanup(self.books.sources.domestic.shutdown)
        self.addCleanup(engine.cache.db.close)

    def ask(self, text, selected=None):
        job = Job()
        job.selected = selected
        job.acquire = True
        self.books.run(job, text)
        return job.answer

    def test_series_before_model_and_personal_transfer(self):
        for private in (False, True):
            if private:
                self.books.public = False
                self.books.cascade = Mock()
            for query in (
                "哈利波特",
                "哈利·波特 EPUB",
                "我想看哈利波特系列",
                "哈里波特",
                "罗琳的哈利波特",
            ):
                with self.subTest(query=query):
                    answer = self.ask(query)
                    self.assertEqual(answer.get("intent"), "series")
                    self.assertEqual(answer["state"], "confirm")
                    self.assertEqual(
                        [b["title"] for b in answer["items"][:2]], [FIRST, SECOND]
                    )
                    self.assertEqual(len(answer["items"]), 7)
                    self.assertFalse(
                        any(b.get("files") or b.get("url") for b in answer["items"])
                    )
                    self.assertEqual(len({b["choice"] for b in answer["items"]}), 7)
            if private:
                self.books.cascade.extend.assert_not_called()
                self.books.cascade.warm.assert_not_called()
        self.books.interpret.assert_not_called()

    def test_choice_keeps_volume_and_format_and_does_not_loop(self):
        q = "哈利波特 EPUB"
        choices_ = self.ask(q)["items"]
        self.assertEqual(len(choices_), 7)
        picked = choices_[1]
        self.assertEqual(choices.bound_query(q, picked), f"{SECOND} {AUTHOR} EPUB")
        out = self.ask(q, picked)
        self.assertEqual(out["state"], "missing")
        self.assertIn("公开", out["message"])
        self.assertEqual(out["requested"], "EPUB")
        self.books.interpret.assert_not_called()

    def test_ordinal_aliases_and_out_of_range(self):
        for name in [
            "哈利波特2",
            "哈利·波特第二册",
            "哈利波特第２部 PDF",
            "哈里波特二",
        ]:
            out = self.ask(name)
            self.assertEqual([r["title"] for r in out["items"]], [SECOND], name)
        self.assertEqual(self.ask("哈利波特第9册")["state"], "clarify")

    def test_foreign_title_and_translation_are_not_interchangeable(self):
        for name in ["Harry Potter", "哈利波特英文版"]:
            out = self.ask(name)
            self.assertEqual(len(out["items"]), 7)
            self.assertIn("Harry Potter and", out["items"][0]["title"])
        self.assertEqual(len(self.ask("指环王")["items"]), 3)
        self.assertEqual(len(self.ask("魔戒")["items"]), 3)
        for query in [
            "哈利波特 张三",
            "哈利波特 精装",
            "哈利波特 9787121432408",
            "哈利波特漫画",
            "哈利波特 英汉对照",
            "哈利波特 纸书",
            "哈利波特 全集",
        ]:
            self.assertNotEqual(self.ask(query).get("intent"), "series", query)

    def test_creator_aliases_return_the_canonical_volumes(self):
        for q in ["罗琳", "J.K. Rowling", "J·K·罗琳的书", "羅琳"]:
            out = self.ask(q)
            self.assertEqual(out.get("intent"), "author", q)
            self.assertIn(FIRST, [x["title"] for x in out["items"]])
        self.assertEqual(self.ask("刘慈欣")["items"][0]["title"], "三体三部曲")

    def test_unlisted_series_can_be_proposed_only_as_confirmable_text(self):
        hints = [
            "奇境一｜程某",
            "奇境一｜程某",
            "奇境二｜程某",
            "奇境三｜秦某",
            "https://bad.example｜程某",
            "奇境四｜程某",
            "奇境五｜程某",
        ]
        self.books.interpret.return_value = intent_relay.clean(
            dict(intent="series", title="奇境", author="程某", suggestions=hints)
        )
        out = self.ask("奇境系列")
        self.assertEqual(out.get("intent"), "series")
        self.assertEqual(
            [x["title"] for x in out["items"]], ["奇境一", "奇境二", "奇境四", "奇境五"]
        )
        self.assertNotIn("https://", str(out))
        self.assertTrue(
            all(not x.get("files") and not x.get("ready") for x in out["items"])
        )

    def test_plot_hint_can_land_on_series(self):
        self.books.interpret.return_value = dict(
            intent="clue", title="哈利波特", author="J.K. Rowling"
        )
        result_ = self.ask("额头有闪电疤的男孩去了魔法学校")
        self.assertEqual(result_.get("intent"), "series")
        self.assertEqual(len(result_["items"]), 7)

    def test_precise_title_is_not_an_invitation_to_browse_siblings(self):
        self.assertNotEqual(self.ask(FIRST).get("intent"), "series")
        self.assertNotEqual(self.ask("哈利波特与魔法石").get("intent"), "series")


class Transfers(TestCase):
    def setUp(self):
        self.engine = Engine()
        self.c = cascade.Cascade(self.engine)
        self.addCleanup(self.c.pool.shutdown)
        self.addCleanup(self.engine.cache.db.close)
        self.row = dict(
            name=FIRST,
            language="Chinese",
            extension="EPUB",
            authors=[AUTHOR],
            url="a",
            libgen_md5="a" * 32,
        )
        self.client = dict(self.row, url="z")
        self.client.pop("libgen_md5")
        self.c.transfer = Mock(return_value=dict(status="live", data=b"from-client"))
        self.c.transfer_archive = Mock(return_value=dict(status="error"))
        self.enterContext(patch.object(file_store, "lookup", return_value=None))
        self.register = self.enterContext(
            patch.object(
                file_store,
                "register",
                side_effect=lambda q, raw, fmt, item, spec: dict(
                    item, files=[dict(format=fmt)]
                ),
            )
        )
        self.job = Job()
        self.job.selected = dict(title=FIRST, author=AUTHOR, kind="volume")
        self.job.acquire = True
        self.query = choices.bound_query("哈利波特 EPUB", self.job.selected)
        self.plan = dict(title=FIRST, author=AUTHOR, guessed=False)
        self.job.emit("plan", "选定分册", **self.plan)
        self.ans = result("catalog", "", [self.job.selected])

    def test_true_series_suffix_allows_matching_but_not_wrong_number_or_book(self):
        for title in [FIRST + " (哈利·波特 #1)", FIRST + "（哈利波特 #01）"]:
            self.assertTrue(acquire.matches(FIRST, dict(self.row, name=title)), title)
        for title in [
            FIRST + " (哈利·波特 #2)",
            FIRST + " (别的系列 #1)",
            FIRST + " (精读 #1)",
            SECOND + " (哈利波特 #2)",
            FIRST + " (导读)",
        ]:
            self.assertFalse(acquire.matches(FIRST, dict(self.row, name=title)), title)
        self.assertTrue(
            acquire.matches("木星与木卫", dict(self.row, name="木星与木卫 (木星 #3)"))
        )

    def test_source_credit_aliases_are_work_scoped(self):
        for author in ["J. K. Rowling", "Rowling J.K.", "J·K·羅琳"]:
            row = dict(self.row, authors=[author])
            self.assertIs(acquire.pick(self.plan, self.query, [row], self.ans), row)
        for by in [["另一作者", "J.K.罗琳"], ["A. Rowling"], ["罗林"]]:
            self.assertIsNone(
                acquire.pick(
                    self.plan, self.query, [dict(self.row, authors=by)], self.ans
                )
            )
        other = dict(self.row, name="另一作品", authors=["J.K. Rowling"])
        self.assertIsNone(
            acquire.pick(
                dict(title="另一作品", author=AUTHOR),
                "另一作品 " + AUTHOR,
                [other],
                self.ans,
            )
        )

    def test_punctuation_failure_uses_distinct_verified_copy_before_quota(self):
        compact = FIRST.replace("·", "")
        twin = dict(self.row, name=compact, url="copy", libgen_md5="b" * 32)

        def source(name, key):
            if name == cascade.LIBGEN:
                return ([self.row, twin] if key == compact else [self.row]), "live"
            return ([self.client] if name == cascade.ZLIB else []), "live"

        self.c.source = source
        self.c.transfer_archive.side_effect = [
            dict(status="error"),
            dict(status="live", data=b"ok"),
        ]
        out = self.c.extend(self.job, self.query, self.ans)
        self.assertEqual(out["state"], "download")
        self.c.transfer.assert_not_called()
        self.assertEqual(
            [x.args[0]["url"] for x in self.c.transfer_archive.call_args_list],
            ["a", "copy"],
        )
        self.assertNotIn("acquire_issue", self.job.metrics)

    def test_real_catalogue_markers_work_on_unregistered_series(self):
        self.job.selected = None
        self.job.events = []
        self.job.emit("plan", "系列", title="海岛", author="林月", guessed=False)
        rows = [
            dict(self.row, name=f"海岛与{suffix} (海岛 #{number})", authors=["林月"])
            for number, suffix in [(2, "青山"), (1, "白云"), (1, "白云")]
        ]
        self.c.source = lambda name, key: (rows if name == cascade.ZLIB else [], "live")
        out = self.c.extend(self.job, "海岛", result("empty", ""))
        self.assertEqual(out.get("intent"), "series")
        self.assertEqual(
            [r["title"] for r in out["items"]], ["海岛与白云", "海岛与青山"]
        )
        self.c.transfer.assert_not_called()

    def test_failed_no_quota_copy_can_offer_other_source_but_never_spend(self):
        self.c.source = lambda name, key: (
            [self.client] if name == cascade.ZLIB else [],
            "live",
        )
        self.job.search_key = FIRST
        acquire.reserve(self.job, self.plan, self.query, self.row, self.ans)
        next_job = Job()
        out = acquire.resume(self.c, next_job, self.job.reservation)
        self.assertEqual(out.get("intent"), "acquire")
        self.assertIn("额度", out["message"])
        self.assertTrue(out.get("retryFree"))
        self.assertEqual(next_job.metrics["archive_outcomes"], ["error"])
        self.assertEqual(next_job.reservation[2]["url"], "z")
        self.c.transfer.assert_not_called()
        self.assertNotIn("libgen_md5", str(out))

    def test_transient_copy_gets_one_recheck_after_distinct_copies(self):
        self.c.transfer_archive.side_effect = [
            dict(status="error", transient=True),
            dict(status="missing"),
            dict(status="live", data=b"ok"),
        ]
        twin = dict(self.row, url="copy", libgen_md5="b" * 32)
        with patch("findall.acquire.sleep") as pause:
            out = acquire.deliver(
                self.c, self.job, self.plan, self.query, dict(self.row, copies=[twin])
            )
        pause.assert_called_once()
        self.assertEqual(out["state"], "download")
        self.assertEqual(
            self.job.metrics["archive_outcomes"], ["upstream", "missing", "ok"]
        )
        self.assertEqual(
            [c.args[0]["url"] for c in self.c.transfer_archive.call_args_list],
            ["a", "copy", "a"],
        )
        self.c.transfer.assert_not_called()

    def test_transient_does_not_retry_after_rate_limit_or_invalid_copy(self):
        for status in ("limited", "cooldown", "storage", "budget", "busy"):
            job = Job()
            self.c.transfer_archive.reset_mock()
            self.c.transfer_archive.side_effect = [
                dict(status="timeout", transient=True),
                dict(status=status),
            ]
            target = dict(self.row, copies=[dict(self.row, url="copy")])
            self.assertIsNone(
                acquire.deliver(self.c, job, self.plan, self.query, target)
            )
            self.assertEqual(self.c.transfer_archive.call_count, 2)
            self.assertEqual(job.metrics["archive_outcomes"], ["timeout", status])
        self.c.transfer.assert_not_called()

    def test_no_retry_on_permanent_or_unclassified_transport_errors(self):
        from time import monotonic
        from findall import archive_files as af
        from findall.tests.test_archive_files import response, AD, ROW

        for code in (404, 403, 429, 500, 502, 503, 504):
            with patch.object(af, "session") as factory:
                s = factory.return_value.__enter__.return_value
                s.get.side_effect = [response(AD), response(status=code)]
                r = af.fetch(ROW, monotonic() + 20)
                self.assertEqual(
                    bool(r.get("transient")), code in (500, 502, 503, 504), code
                )

    def test_quota_failure_cannot_spend_twice(self):
        self.job.search_key = FIRST
        self.c.transfer.return_value = dict(status="timeout")
        acquire.reserve(self.job, self.plan, self.query, self.client, self.ans)
        out = acquire.resume(self.c, Job(), self.job.reservation)
        self.assertEqual(out["state"], "retry")
        self.c.transfer.assert_called_once()


class ShortQueries(TestCase):
    def test_title_fragment_retains_homonyms_and_format(self):
        out = discovery.homonyms(Job(), "精英都是时间控 PDF", False)
        self.assertIsNotNone(out)
        self.assertEqual({x["author"] for x in out["items"]}, {"许征", "桦泽紫苑"})
        self.assertEqual(out["requested"], "PDF")
        for q in ["控", "精英都是时间控 张三", "时间", "为什么精英都是时间控 出版社"]:
            self.assertIsNone(discovery.homonyms(Job(), q, False))

    def test_small_typo_only_suggests_never_auto_delivers(self):
        out = discovery.homonyms(Job(), "为什么精英都是时间空", False)
        self.assertIsNotNone(out)
        self.assertEqual(out["state"], "confirm")
        self.assertEqual(len(out["items"]), 2)


class Resilience(TestCase):
    def test_localized_primary_credit_beats_alias_only_and_volume_annotation(self):
        marked = dict(
            name=FIRST + " (哈利·波特 #1)",
            language="Chinese",
            extension="EPUB",
            authors=[AUTHOR],
            isbn="9787121432408",
        )
        native = dict(marked, name=FIRST, isbn="")
        translated = dict(marked, name=FIRST, authors=["J.K. Rowling"])
        answer = result("empty", "")
        selected = acquire.pick(
            dict(title=FIRST, author=AUTHOR),
            FIRST,
            [translated, marked, native],
            answer,
        )
        self.assertIs(selected, native)

    def test_approval_retry_with_another_request_id_does_not_transfer_twice(self):
        from findall.tasks import Jobs
        from threading import Event

        with patch("findall.tasks.time", return_value=100):
            books = Mock(cascade=True)
            jobs = Jobs(books)
            self.addCleanup(jobs.pool.shutdown)
            parent = Job()
            parent.query = "资料"
            parent.signature = ("资料", None, False, False)
            parent.requests = set()
            parent.reservation = ("server-only",)
            parent.finish(result("confirm", "", [dict(choice=parent.id + ".0")]))
            jobs.jobs[parent.id] = parent
            ready = Event()

            def finish(job, q):
                job.finish(result("retry", "", reason="timeout"))
                ready.set()

            books.run.side_effect = finish
            choice = parent.id + ".0"
            first = jobs.submit(
                "资料", acquire=True, choice=choice, request_id="1" * 32
            )
            self.assertTrue(ready.wait(1))
            next_ = jobs.submit(
                "资料", acquire=True, choice=choice, request_id="2" * 32
            )
            self.assertEqual(first["id"], next_["id"])
            self.assertEqual(books.run.call_count, 1)

    def test_real_http_error_does_not_get_reported_as_unknown(self):
        from findall import archive_files as af
        from findall.tests.test_archive_files import response, AD, ROW
        from time import monotonic

        for code, reason in [(429, "limited"), (404, "missing"), (410, "missing")]:
            with patch.object(af, "session") as factory:
                s = factory.return_value.__enter__.return_value
                s.get.side_effect = [
                    response(AD),
                    response(status=code, **{"Content-Type": "text/html"}),
                ]
                self.assertEqual(af.fetch(ROW, monotonic() + 10)["status"], reason)

    def test_error_for_unavailable_version_is_actionable(self):
        from findall import recovery

        for issue in ("missing", "error"):
            j = Job()
            j.metrics.update(archive_attempts=2, acquire_issue=issue)
            out = recovery.unresolved(j, result("empty", ""), "", None)
            self.assertNotEqual(out["reason"], "error")
            self.assertIn("2", out["message"])
            self.assertFalse(out["items"])

    def test_two_failed_transfers_cannot_consume_two_units_on_retry(self):
        j = Job()
        j.search_key = FIRST
        j.selected = dict(title=FIRST, author=AUTHOR)
        plan = dict(title=FIRST, author=AUTHOR)
        client = dict(
            name=FIRST,
            authors=[AUTHOR],
            extension="EPUB",
            url="client",
            language="Chinese",
        )
        plain = dict(client, url="archive", libgen_md5="c" * 32, provider_only=True)
        c = Mock()
        c.blocked.return_value = False
        c.transfer_archive.return_value = dict(status="error")
        acquire.reserve(j, plan, FIRST, plain, result("empty", ""))
        with patch.object(file_store, "lookup", return_value=None):
            out = acquire.resume(c, Job(), j.reservation)
        self.assertEqual(out["state"], "retry")
        c.source.assert_not_called()
        c.transfer.assert_not_called()


class CatalogueIsolation(TestCase):
    def setUp(self):
        self.e = Engine()
        self.b = Books(self.e, None, private=True)
        self.addCleanup(self.e.cache.db.close)
        self.addCleanup(self.b.cascade.pool.shutdown)
        self.addCleanup(self.b.sources.pool.shutdown)
        self.addCleanup(self.b.sources.domestic.shutdown)

    def test_failed_optional_spelling_cannot_prevent_a_known_file(self):
        from findall import archive_files
        from unittest.mock import patch

        c = self.b.cascade
        c.public = Mock(side_effect=TimeoutError)
        c.source(cascade.LIBGEN, "另一条线索")
        with patch.object(
            archive_files, "fetch", return_value=dict(status="live", data=b"ok")
        ):
            self.assertEqual(c.transfer_archive({}, Job())["status"], "live")
        with patch.object(archive_files, "fetch", return_value=dict(status="limited")):
            self.assertEqual(c.transfer_archive({}, Job())["status"], "limited")
        self.assertEqual(c.transfer_archive({}, Job())["status"], "cooldown")

    def test_detailed_title_can_hit_cache_from_a_previous_selection(self):
        row = dict(
            title=FIRST,
            author=AUTHOR,
            source="个人客户端",
            note=AUTHOR,
            files=[{"format": "EPUB"}],
        )
        bound = FIRST + " " + AUTHOR
        with (
            patch(
                "findall.file_store.lookup",
                side_effect=lambda q: row if q == bound else None,
            ),
            patch("findall.shelf.match", return_value=None),
            patch("findall.file_store.supplement", return_value=None),
            patch("findall.public_files.direct", return_value=None),
            patch("findall.public_files.extra", return_value=None),
            patch.object(self.b, "identify", return_value=result("empty", "")) as model,
            patch.object(self.b.cascade, "extend", side_effect=lambda j, q, a: a),
            patch.object(self.b.cascade, "warm"),
        ):
            j = Job()
            j.acquire = False
            self.b.run(j, "哈利波特与魔法石")
            self.assertEqual(j.answer["state"], "download")
            model.assert_not_called()

    def test_explicit_series_book_never_normalizes_other_authors_or_qualifiers(self):
        from findall import volumes

        for q in (
            FIRST + " 其他作者",
            FIRST + " 9787121432408",
            FIRST + " 2011年",
            FIRST + " 英文版",
            FIRST + " 原版",
            FIRST + " 精装",
            FIRST + "（节选）",
            FIRST + " 第2版",
            FIRST + " 扫描版",
        ):
            self.assertIsNone(volumes.exact(q), q)

    def test_real_rate_limit_still_applies_to_transfers(self):
        from findall import archive_files

        c = self.b.cascade
        c.public = Mock(return_value={"status": "limited", "rows": []})
        c.source(cascade.LIBGEN, "测试限流")
        with patch.object(archive_files, "fetch") as read:
            self.assertEqual(c.transfer_archive({}, Job())["status"], "cooldown")
            read.assert_not_called()


class NumberedTitles(TestCase):
    def test_selected_volume_queries_the_series_index_without_swapping_translations(
        self,
    ):
        from findall import volumes

        c = Mock()
        c.source.return_value = (
            [dict(name="魔戒 第2部 双塔奇兵", libgen_md5="b" * 32)],
            "cache",
        )
        group = volumes.exact("魔戒：双塔奇兵")
        self.assertIsNotNone(group)
        out = cascade.Cascade.expand_spelling(c, Job(), group["title"], [])
        c.source.assert_called_once_with(cascade.LIBGEN, "魔戒")
        self.assertTrue(acquire.matches(group["title"], out[0]))
        self.assertFalse(acquire.matches("魔戒：双塔殊途", out[0]))
        self.assertEqual(volumes.exact("魔戒：双塔殊途")["title"], "魔戒：双塔殊途")
        self.assertEqual(volumes.exact("魔戒：王者归来")["title"], "魔戒：王者归来")
        self.assertTrue(
            acquire.matches("魔戒：王者归来", dict(name="魔戒 王者归来 第3部"))
        )
        self.assertFalse(
            acquire.matches("魔戒：王者归来", dict(name="魔戒 王者归来 第2部"))
        )
        self.assertFalse(
            acquire.matches("魔戒：王者归来", dict(name="魔戒 王者归来 第3部 解读"))
        )

    def test_ordinal_must_belong_to_this_part_and_have_the_exact_subtitle(self):
        title = "魔戒：魔戒再现"
        for name in [
            "魔戒（第一部）: 魔戒再现 2002.4 第二版",
            "魔戒1：魔戒再现",
            "魔戒 第1部 魔戒再现",
        ]:
            self.assertTrue(acquire.matches(title, {"name": name}), name)
        for name in [
            "魔戒（第二部）: 魔戒再现",
            "魔戒（前传）: 霍比特人",
            "魔戒 第1部 魔戒再现（解读）",
            "魔戒 第1部 魔戒再现与双塔殊途",
            "魔戒 第1部 魔戒再现 导读",
            "另一系列 第1部 魔戒再现",
        ]:
            self.assertFalse(acquire.matches(title, {"name": name}), name)

    def test_series_from_a_guess_marked_as_title_still_requires_the_picker(self):
        b = Mock(cascade=None)
        b.sources.get.return_value = ([], "live")
        for kind in ["clue", "title", "series"]:
            plan = dict(
                intent=kind, title="哈利·波特", author="J.K.罗琳", uncertain=True
            )
            j = Job()
            answer = discovery.resolved(b, j, "去霍格沃茨上学的孩子", plan)
            self.assertEqual((answer or {}).get("intent"), "series", kind)

    def test_rollup_requires_real_siblings_and_a_bounded_choice_count(self):
        j = Job()
        hints = [dict(title="星河" + str(i), author="李某") for i in range(14)]
        offer = choices.offer(j, "星河", hints)
        self.assertLessEqual(len(offer["items"]), 10)

    def test_clean_bibliographic_credit_only_removes_stray_terminal_separator(self):
        from findall.identity import primary

        self.assertEqual(primary("彼得·沃茨,"), "彼得·沃茨")
        self.assertEqual(primary("Smith, Jane"), "Smith, Jane")
