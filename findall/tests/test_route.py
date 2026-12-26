"""Generic private lookup tests. No fixtures from the user's example books."""

import time
from unittest import TestCase
from unittest.mock import Mock, patch, ANY

from findall import acquire, cascade, choices, identity, file_store
from findall.engine import Engine, result
from findall.tasks import Job, Jobs, Books


TITLE = "越过海岸线"
WRITER = "玛丽·瓦伦丁"
CODE = "9787121432408"
PLAN = dict(title=TITLE, author=WRITER, guessed=False)
TARGET = dict(
    name=TITLE,
    authors=[WRITER],
    extension="EPUB",
    language="Chinese",
    isbn=CODE,
    url="client-result",
    year="2021",
)


class Routes(TestCase):
    def setUp(self):
        self.engine = Engine()
        self.books = Books(self.engine, None, private=True)
        self.client = self.books.cascade
        self.jobs = Jobs(self.books)
        self.addCleanup(self.engine.cache.db.close)
        for pool in (
            self.books.sources.pool,
            self.books.sources.domestic,
            self.client.pool,
            self.jobs.pool,
        ):
            self.addCleanup(pool.shutdown)
        self.ans = result("empty", "")
        self.client.transfer = Mock(
            return_value={"status": "live", "data": b"unverified"}
        )
        self.enterContext(patch.object(file_store, "lookup", return_value=None))
        self.enterContext(patch.object(file_store, "supplement", return_value=None))
        self.enterContext(patch("findall.shelf.match", return_value=None))
        self.enterContext(patch("findall.public_files.direct", return_value=None))
        self.enterContext(patch("findall.public_files.extra", return_value=None))
        self.enterContext(
            patch("findall.delivery.attach", side_effect=lambda j, q, a: a)
        )

    def job(self, acquire=True, **kw):
        j = Job()
        j.acquire = acquire
        j.emit("plan", "test", **dict(PLAN, **kw))
        return j

    def source(self, data):
        def lookup(name, q):
            return (
                (data.get(q, []), "live") if name == cascade.ZLIB else ([], "limited")
            )

        self.client.source = Mock(side_effect=lookup)

    def run_job(self, q, **kw):
        first = self.jobs.submit(q, **kw)
        for _ in range(120):
            view = self.jobs.get(first["id"])
            if view["status"] == "done":
                return view
            time.sleep(0.02)
        self.fail("timeout")

    def test_direct_url_can_continue_without_another_model_call(self):
        self.source({TITLE: [TARGET]})

        def identify(job, q, local):
            job.emit("plan", "test", **PLAN)
            return self.ans

        self.books.identify = Mock(side_effect=identify)
        view = self.run_job(TITLE)
        ans = view["result"]
        self.assertEqual((ans["state"], ans["intent"]), ("confirm", "acquire"))
        self.assertNotIn("client-result", str(view))
        self.assertNotIn("files", ans["items"][0])
        self.client.transfer.assert_not_called()
        choice = ans["items"][0]["choice"]
        with self.assertRaises(ValueError):
            self.jobs.submit(TITLE, choice=choice)
        with self.assertRaises(LookupError):
            self.jobs.submit("别的书", choice=choice, acquire=True)
        value = dict(source="test", files=[dict(format="EPUB")])
        with patch.object(file_store, "register", return_value=value):
            kw = dict(choice=choice, acquire=True, request_id="a" * 32)
            saved = self.run_job(TITLE, **kw)
            self.assertEqual(saved["result"]["state"], "download")
            self.assertEqual(saved["id"], self.run_job(TITLE, **kw)["id"])
        self.client.transfer.assert_called_once_with(
            TITLE, TARGET["url"], "EPUB", progress=ANY, deadline=ANY
        )
        self.books.identify.assert_called_once()

    def test_unknown_title_reaches_catalogue_but_never_spends(self):
        self.source({TITLE: [TARGET]})
        self.books.sources.get = Mock(return_value=([], "live"))
        unknown = dict(
            title="", original="", author="", intent="unknown", uncertain=True
        )
        with patch(
            "findall.agent.invoke", side_effect=lambda m, q, fn, metrics: fn(unknown)
        ):
            out = self.run_job(TITLE, acquire=True)["result"]
            self.assertEqual(out["state"], "confirm")
            self.assertEqual(out["items"][0]["author"], WRITER)
            self.assertTrue(out["metrics"]["literal_retry"])
            self.assertEqual(
                self.run_job("只记得是绿色封面", acquire=True)["result"]["state"],
                "clarify",
            )
        self.client.transfer.assert_not_called()

    def test_sparse_author_uses_live_catalogue_then_reuses_original_search(self):
        from findall import discovery

        other = dict(TARGET, name="未读作品", authors=["他人", WRITER])
        self.source(
            {WRITER: [TARGET, TARGET, other, dict(TARGET, name=TITLE + "导读")]}
        )
        j = Job()
        j.acquire = True
        with (
            patch.object(discovery, "online_rows", return_value=[]),
            patch.object(discovery, "records", return_value=[]),
        ):
            out = discovery.by_author(self.books, j, WRITER, WRITER, {})
        self.assertEqual([b["title"] for b in out["items"]], [TITLE])
        selected = self.job(False)
        selected.selected = out["items"][0]
        q = choices.bound_query(WRITER, selected.selected)
        ready = self.client.extend(selected, q, self.ans)
        self.assertEqual(ready["intent"], "acquire")
        self.assertEqual(selected.search_key, WRITER)
        self.client.transfer.assert_not_called()

    def test_second_pass_keeps_ambiguity_gate(self):
        specific = TITLE + " 瓦伦丁"
        self.source({specific: [TARGET, dict(TARGET, authors=["夏作家"], isbn="")]})
        j = self.job()
        ans = self.client.extend(j, TITLE, self.ans)
        self.assertEqual(ans["state"], "confirm")
        self.assertEqual(len(ans["items"]), 2)
        self.client.transfer.assert_not_called()

    def test_anna_number_refines_only_a_read_only_search(self):
        hint = dict(TARGET, url="metadata-only")

        def src(name, q):
            if name == cascade.ANNA:
                return [hint], "live"
            if name == cascade.ZLIB:
                if q == TITLE:
                    time.sleep(0.02)
                return ([TARGET] if q == CODE else []), "live"
            return [], "error"

        self.client.source = src
        j = self.job(False)
        a = self.client.extend(j, TITLE, self.ans)
        self.assertEqual(a["intent"], "acquire")
        self.assertEqual(j.search_key, CODE)
        self.assertNotIn(hint["url"], str(a))
        self.client.transfer.assert_not_called()

    def test_isbn_search_without_model_title_offers_bound_title(self):
        self.source({CODE: [TARGET, dict(TARGET, name="不同书名", isbn="")]})
        j = self.job(title=CODE, author="", guessed=True)
        a = self.client.extend(j, CODE, self.ans)
        self.assertEqual(a["state"], "confirm")
        self.assertEqual([(i["title"], i["isbn"]) for i in a["items"]], [(TITLE, CODE)])
        self.client.transfer.assert_not_called()

    def test_pdf_is_a_choice_only_after_epub_search_exhausted(self):
        pdf = dict(TARGET, extension="PDF")
        self.source({TITLE: [pdf]})
        j = self.job()
        a = self.client.extend(j, TITLE + " EPUB", self.ans)
        self.assertEqual(a["alternateFormat"], "PDF")
        self.assertEqual(j.reservation[1], TITLE + " PDF")
        self.assertEqual(j.reservation[-1], TITLE)
        self.client.transfer.assert_not_called()
        self.source({TITLE: [pdf], TITLE + " 瓦伦丁": [TARGET]})
        k = self.job(False)
        a = self.client.extend(k, TITLE + " EPUB", self.ans)
        self.assertNotIn("alternateFormat", a)
        self.assertEqual(k.reservation[2], TARGET)
        self.client.transfer.assert_not_called()

    def test_explicit_isbn_is_not_relaxed(self):
        self.source({TITLE: [dict(TARGET, isbn="")], CODE: [TARGET]})
        j = self.job(False)
        a = self.client.extend(j, TITLE + " " + CODE, self.ans)
        self.assertEqual(a["intent"], "acquire")
        self.assertEqual(j.search_key, CODE)
        self.client.transfer.assert_not_called()

    def test_only_one_transfer_and_next_explicit_try_skips_rejected_copy(self):
        self.source({TITLE: [TARGET, dict(TARGET, url="second")]})
        with patch.object(file_store, "register", side_effect=ValueError("bad")):
            j = self.job()
            a = self.client.extend(j, TITLE, self.ans)
            self.assertEqual(choices.terminal(j, TITLE, a)["reason"], "invalid_file")
        self.client.transfer.assert_called_once_with(
            TITLE, "client-result", "EPUB", progress=j.received, deadline=j.start + 585
        )
        nextjob = self.job(False)
        a = self.client.extend(nextjob, TITLE, self.ans)
        self.assertTrue(nextjob.metrics["excluded_bad_file"])
        self.assertEqual(nextjob.reservation[2]["url"], "second")
        self.assertEqual(a["intent"], "acquire")
        self.client.transfer.assert_called_once()

    def test_check_reason_survives_retry_and_does_not_spend_twice(self):
        self.source({TITLE: [TARGET]})
        with patch.object(
            file_store, "register", side_effect=file_store.InvalidFile("wrong_edition")
        ):
            for _ in range(2):
                j = self.job()
                a = self.client.extend(j, TITLE, self.ans)
                self.assertEqual(
                    choices.terminal(j, TITLE, a)["reason"], "wrong_edition"
                )
        self.assertEqual(self.client.transfer.call_count, 1)

    def test_no_confirmation_if_all_rejected(self):
        self.source({TITLE: [TARGET]})
        self.client.reject(TITLE, TARGET["url"])
        j = self.job(False)
        a = self.client.extend(j, TITLE, self.ans)
        self.assertEqual(choices.terminal(j, TITLE, a)["reason"], "invalid_file")
        self.client.transfer.assert_not_called()

    def test_uncertain_transfer_is_never_automatically_repeated(self):
        self.source({TITLE: [TARGET, dict(TARGET, url="second")]})
        self.client.transfer.return_value = {"status": "timeout"}
        j = self.job()
        a = self.client.extend(j, TITLE, self.ans)
        self.assertEqual(choices.terminal(j, TITLE, a)["reason"], "timeout")
        self.client.transfer.assert_called_once()

    def test_distinguish_login_and_session_limits(self):
        for status in ("login", "limited", "timeout", "busy"):
            self.client.source = lambda name, q: ([], status)
            j = self.job(False)
            a = self.client.extend(j, TITLE, self.ans)
            self.assertEqual(choices.terminal(j, TITLE, a)["reason"], status)
        self.client.transfer.assert_not_called()

    def test_bad_native_lookup_uses_pair_without_hiding_login(self):
        with patch("findall.ops.book_client.search", return_value={"status": "login"}):
            self.assertEqual(self.client.client(TITLE)["status"], "login")
            self.client.relay.request = Mock(
                return_value={"status": "live", "rows": [TARGET]}
            )
            self.assertEqual(self.client.client(TITLE)["status"], "paired")

    def test_credit_normalization_and_variants(self):
        for raw in (
            "[英] 玛丽·瓦伦丁 著",
            "玛丽·瓦伦丁 (Mary Valentine) 著",
            "玛丽·瓦伦丁著；王某译",
        ):
            self.assertEqual(identity.primary(raw), WRITER)
        rows = [
            dict(TARGET, authors=[raw])
            for raw in (WRITER, "[英] " + WRITER + " 著", TITLE + ".pdf")
        ]
        self.assertIsNone(acquire.disambiguate(Job(), PLAN, TITLE, rows, self.ans))
        self.assertTrue(
            acquire.pick(
                PLAN, TITLE, [dict(TARGET, name=TITLE + " (增订本) = Across")], self.ans
            )
        )
        self.assertFalse(
            acquire.pick(PLAN, TITLE, [dict(TARGET, name=TITLE + "（导读）")], self.ans)
        )

    def test_short_author_is_not_a_substring_match(self):
        for name, code, expected in [
            ("瓦伦丁", CODE, True),
            ("瓦伦丁", "", False),
            ("桑德·瓦伦丁", CODE, False),
            ("其他人；瓦伦丁译", CODE, False),
        ]:
            row = dict(TARGET, authors=[name], isbn=code)
            self.assertEqual(
                bool(acquire.pick(PLAN, TITLE + " " + WRITER, [row], self.ans)),
                expected,
            )
