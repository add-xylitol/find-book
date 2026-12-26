"""Offline cross-provider and transfer tests. Never use a real reader or book."""

from hashlib import md5, sha256
from time import monotonic
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from bs4 import BeautifulSoup
import requests
from findall import archive_files as files, cascade, file_store, choices
from findall.engine import Cache, result
from findall.tasks import Job

TITLE = "越过星河"
BY = "林南"
DATA = b"%PDF-" + b"x" * 1024
ID = md5(DATA, usedforsecurity=False).hexdigest()
ROW = dict(
    name=TITLE,
    authors=[BY],
    language="Chinese",
    extension="PDF",
    url=files.BASE + "/file.php?md5=" + ID,
    libgen_md5=ID,
)
ANNA = "https://en.annas-archive.gl/md5/" + ID + "?r=1"
PATH = "get.php?md5=" + ID + "&key=" + ("a" * 16)
AD = f'<a href="{PATH}">GET</a>'.encode()


def response(data=b"", status=200, **headers):
    mock = MagicMock(status_code=status, headers=headers)
    mock.iter_content.return_value = [data]
    mock.__enter__.return_value = mock
    return mock


class Transport(TestCase):
    def get(self, responses, row=ROW):
        with patch.object(files, "session") as factory:
            s = factory.return_value.__enter__.return_value
            s.get.side_effect = responses
            reply = files.fetch(row, monotonic() + 20)
            self.assertTrue(
                all(c.kwargs["allow_redirects"] is False for c in s.get.call_args_list)
            )
            return reply

    def test_catalogue_row_preserves_exact_file_identity(self):
        cells = [
            '<a href="series.php?id=1">Series</a><a href="edition.php?id=12">Moon</a>'
            '<a href="edition.php?id=12">9787121432408</a>',
            "Stone, Jane (author)",
            "",
            "2020",
            "English",
            "",
            "",
            "pdf",
            f'<a href="/ads.php?md5={ID}&download=1">1</a>',
        ]

        def parse():
            html = "<tr>" + "".join("<td>" + c + "</td>" for c in cells) + "</tr>"
            return cascade.parse_public(cascade.LIBGEN, html)[0]

        row = parse()
        self.assertEqual(
            (row["name"], row["authors"], row["isbn"], row["libgen_md5"]),
            ("Moon", ["Jane Stone"], "9787121432408", ID),
        )
        cells[-1] = f'<a href="https://other.invalid/ads.php?md5={ID}">1</a>'
        self.assertFalse(parse()["libgen_md5"])

    def test_legacy_metadata_is_bound_to_the_digest(self):
        html = f'<a href="edition.php?id=42">[Series] Moon{{Stone, Jane}}(2022, P)</a> Extension: PDF MD5: {ID} SHA256: {sha256(DATA).hexdigest()}'
        doc = BeautifulSoup(html, "html.parser")
        row = files.file_record(doc, ID)
        self.assertEqual((row["name"], row["authors"]), ("Moon", ["Jane Stone"]))
        with self.assertRaises(files.Failure):
            files.file_record(doc, "0" * 32)
        self.assertEqual(self.get([response(AD), response(DATA)], row)["data"], DATA)
        row["libgen_sha256"] = "0" * 64
        self.assertEqual(
            self.get([response(AD), response(DATA)], row)["status"], "invalid_file"
        )

    def test_download_and_safe_redirect(self):
        cdn = "https://cdn2.booksdl.lc/" + PATH
        reply = self.get(
            [response(AD), response(status=307, Location=cdn), response(DATA)]
        )
        self.assertEqual(reply, dict(status="live", data=DATA))

    def test_bad_redirects_never_requested(self):
        for url in (
            "http://libgen.li/" + PATH,
            "https://127.0.0.1/" + PATH,
            "https://cdn2.booksdl.lc.evil.invalid/" + PATH,
            "https://user@libgen.li/" + PATH,
            "https://libgen.li:80/" + PATH,
            PATH.replace(ID, "1" * 32),
            PATH + "&md5=" + ID,
            PATH + "&key=extra",
            "/other/" + PATH,
        ):
            with self.subTest(url=url):
                out = self.get([response(AD), response(status=302, Location=url)])
                self.assertEqual(out, {"status": "invalid_file"})

    def test_errors_are_bounded_and_no_link_leaks(self):
        for stage, reason in [
            (response(b"<html>not a PDF</html>"), "invalid_file"),
            (response(DATA + b"!"), "invalid_file"),
            (
                response(DATA, **{"Content-Length": str(files.MAX_SIZE + 1)}),
                "too_large",
            ),
            (response(status=429), "limited"),
            (response(status=503), "error"),
            (requests.Timeout(PATH), "timeout"),
            (requests.ConnectionError(PATH), "error"),
        ]:
            expected = dict(status=reason)
            if reason in ("error", "timeout"):
                expected["transient"] = True
            self.assertEqual(self.get([response(AD), stage]), expected)
        self.assertEqual(
            self.get([response(b"<title>Blocked</title>")]), dict(status="error")
        )


class Waterfall(TestCase):
    def setUp(self):
        cache = Cache(":memory:")
        self.addCleanup(cache.db.close)
        self.c = cascade.Cascade(SimpleNamespace(cache=cache))
        self.addCleanup(self.c.pool.shutdown)
        self.client = dict(ROW, url="client")
        self.client.pop("libgen_md5")
        self.sources = {
            cascade.ZLIB: ([self.client], "live"),
            cascade.LIBGEN: ([ROW], "live"),
            cascade.ANNA: ([], "suspended"),
        }
        self.c.source = Mock(side_effect=lambda n, q: self.sources[n])
        self.c.transfer = Mock(return_value=dict(status="live", data=DATA))
        self.c.transfer_archive = Mock(return_value=dict(status="live", data=DATA))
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

    def job(self, automatic=True):
        j = Job()
        j.acquire = automatic
        j.emit("plan", "检索", title=TITLE, author=BY, guessed=False)
        return j

    def lookup(self, j):
        return self.c.extend(j, TITLE, result("empty", ""))

    def test_auto_archive_wins_without_quota(self):
        j = self.job()
        self.assertEqual(self.lookup(j)["state"], "download")
        self.assertEqual(j.metrics["file_provider"], cascade.LIBGEN)
        self.assertEqual(self.register.call_args.args[-1]["author_key"], BY)
        self.c.transfer.assert_not_called()

    def test_confirm_without_quota_is_exact_even_after_other_sources_change(self):
        from findall import acquire

        j = self.job(False)
        offer = self.lookup(j)
        self.assertEqual(offer["intent"], "acquire")
        self.assertIn("不消耗", offer["message"])
        self.assertNotIn(ID, str(offer))
        self.c.transfer_archive.assert_not_called()
        another = self.job()
        self.c.transfer_archive.return_value = dict(status="timeout")
        self.assertEqual(
            acquire.resume(self.c, another, j.reservation)["reason"], "timeout"
        )
        self.c.transfer.assert_not_called()

    def test_archive_failure_can_use_client_only_once(self):
        j = self.job()
        self.c.transfer_archive.return_value = dict(status="timeout")
        self.assertEqual(self.lookup(j)["state"], "download")
        self.assertEqual(
            (j.metrics["file_provider"], j.metrics["archive_issue"]),
            ("Z-Library", "timeout"),
        )
        self.c.transfer.assert_called_once()
        self.c.transfer_archive.assert_called_once()

    def test_rejected_archive_tries_distinct_copy_without_quota(self):
        self.sources[cascade.LIBGEN] = (
            [ROW, ROW, dict(ROW, libgen_md5="c" * 32, url="copy")],
            "live",
        )
        self.c.transfer_archive.side_effect = [
            dict(status="invalid_file"),
            dict(status="live", data=DATA),
        ]
        self.assertEqual(self.lookup(self.job())["state"], "download")
        self.assertEqual(
            [i.args[0]["url"] for i in self.c.transfer_archive.call_args_list],
            [ROW["url"], "copy"],
        )
        self.c.transfer.assert_not_called()

    def test_cross_source_ambiguity_is_never_a_file(self):
        self.sources[cascade.ZLIB] = ([dict(self.client, authors=["李东"])], "live")
        j = self.job()
        out = self.lookup(j)
        self.assertEqual(out["state"], "confirm")
        self.assertEqual({i["author"] for i in out["items"]}, {BY, "李东"})
        self.c.transfer.assert_not_called()
        self.c.transfer_archive.assert_not_called()

    def test_second_pass_with_author_and_client_offline(self):
        self.sources[cascade.ZLIB] = ([], "offline")
        self.c.source = Mock(
            side_effect=lambda n, q: (
                (([ROW] if BY in q else []), "live")
                if n == cascade.LIBGEN
                else self.sources[n]
            )
        )
        self.assertEqual(self.lookup(self.job())["state"], "download")
        self.c.transfer.assert_not_called()

    def test_no_file_on_failed_validation_and_no_fallback(self):
        self.sources[cascade.ZLIB] = ([], "live")
        self.register.side_effect = ValueError()
        j = self.job()
        out = choices.terminal(j, TITLE, self.lookup(j))
        self.assertEqual((out["state"], out["reason"]), ("retry", "invalid_file"))
        self.assertEqual(out["items"], [])

    def test_exact_anna_reference_never_queries_the_original_site(self):
        with patch.object(
            files, "describe", return_value=(dict(ROW), "live")
        ) as describe:
            j = self.job()
            out = self.c.direct(j, ANNA)
            describe.assert_called_once_with(ID)
            self.assertTrue(j.metrics["matched_anna_id"])
            self.assertEqual(out["state"], "download")
            self.assertEqual(
                self.c.direct(self.job(), ANNA.replace(".gl/", ".gl.evil/"))["state"],
                "invalid",
            )
        self.c.source.assert_not_called()
        self.c.transfer.assert_not_called()

    def test_missing_reference_cannot_substitute_another_edition(self):
        with patch.object(files, "describe", return_value=(None, "missing")):
            self.assertEqual(self.c.direct(self.job(), ANNA)["state"], "missing")
        self.c.transfer_archive.assert_not_called()
        self.c.transfer.assert_not_called()

    def test_cache_only_mode_performs_no_remote_lookups(self):
        j = self.job()
        j.stored_only = True
        with patch.object(files, "describe") as describe:
            self.assertEqual(self.c.direct(j, ANNA)["state"], "retry")
            self.assertEqual(self.c.direct(j, "LibGen: " + TITLE)["state"], "retry")
            describe.assert_not_called()
            self.c.source.assert_not_called()

    def test_shutdown_notice_is_not_a_catalogue_and_never_receives_titles(self):
        del self.c.source
        with patch(
            "findall.cascade.requests.get",
            return_value=response(
                b"The end of Anna's Archive", **{"Content-Type": "text/html"}
            ),
        ) as http:
            for q in (TITLE, "more"):
                self.assertEqual(self.c.source(cascade.ANNA, q), ([], "suspended"))
            http.assert_called_once()
            self.assertNotIn(TITLE, str(http.call_args))

    def test_failed_cdn_after_confirmation_continues_to_equivalent_file(self):
        from findall import acquire

        self.sources[cascade.LIBGEN] = (
            [
                dict(ROW, year="1990"),
                dict(ROW, year="2001", url="new", libgen_md5="b" * 32),
            ],
            "live",
        )
        self.c.transfer_archive.side_effect = [
            dict(status="error"),
            dict(status="live", data=DATA),
        ]
        j = self.job(False)
        offer = self.lookup(j)
        self.assertIn("其他版本", offer["message"])
        self.assertNotIn("1990", str(offer["items"]))
        self.c.transfer_archive.assert_not_called()
        after = self.job()
        self.assertEqual(
            acquire.resume(self.c, after, j.reservation)["state"], "download"
        )
        self.assertEqual(after.metrics["archive_attempts"], 2)
        self.assertNotIn("acquire_issue", after.metrics)
        self.c.transfer.assert_not_called()

    def test_bound_version_author_and_format_do_not_change(self):
        from findall import acquire

        target = dict(ROW, year="1990")
        alt = dict(ROW, year="2020", url="different", libgen_md5="b" * 32)
        plan = dict(title=TITLE, author=BY)
        for q, selected, other in [
            (TITLE + " 1990年", None, alt),
            (TITLE + " 9787121432408", None, alt),
            (TITLE, dict(year="1990"), alt),
            (TITLE, None, dict(alt, authors=["另一作者"])),
            (TITLE, None, dict(alt, extension="EPUB")),
            (TITLE, None, dict(alt, name=TITLE + "：导读")),
        ]:
            self.assertNotIn(
                "copies",
                acquire.with_copies(
                    target, [other], plan, q, result("empty", ""), selected
                ),
            )

    def test_same_title_english_label_is_not_chinese_text(self):
        from findall import acquire

        plan = dict(title=TITLE, author=BY)
        self.assertIsNone(
            acquire.pick(
                plan, TITLE, [dict(ROW, language="English")], result("empty", "")
            )
        )
        misleading = dict(ROW, name=TITLE + "：另一部作品", isbn="9787121432408")
        self.assertEqual(
            acquire.pick(plan, TITLE, [misleading, ROW], result("empty", "")), ROW
        )

    def test_suspended_site_cannot_leave_a_false_miss_in_the_trace(self):
        j = self.job(False)
        self.lookup(j)
        self.assertEqual(j.metrics.get("anna_status"), "suspended")
        self.assertTrue(
            any(
                e.get("label") == cascade.ANNA and e.get("via") == "skip"
                for e in j.events
            )
        )

    def test_mirror_page_is_a_suggestion_never_a_download(self):
        url = "https://annas-archive.is/books/111-test?do-not-forward=private"
        html = (
            "<table>"
            + "".join(
                f"<tr><td>{k}</td><td>{v}</td></tr>"
                for k, v in [
                    ("Record ID", "111"),
                    ("Route key", "111-test"),
                    ("Title", TITLE),
                    ("Author", BY),
                    ("Format", "PDF"),
                    ("ISBN", "9787121432408"),
                    ("Download", "https://other.invalid"),
                ]
            )
            + "</table>"
        )
        with patch.object(files, "session") as factory:
            s = factory.return_value.__enter__.return_value
            s.get.return_value = response(html.encode())
            j = self.job()
            out = self.c.direct(j, url)
            self.assertEqual(out["state"], "confirm")
            self.assertEqual(out["items"][0]["isbn"], "9787121432408")
            self.assertEqual(out["items"][0]["edition"], "PDF")
            self.assertNotIn("http", str(out))
            self.assertFalse(j.reservation)
            self.c.transfer_archive.assert_not_called()
            self.c.transfer.assert_not_called()
            self.c.source.assert_not_called()
            self.assertEqual(s.get.call_args.args[0], url.split("?")[0])
            self.assertIs(s.get.call_args.kwargs["allow_redirects"], False)
            s.get.return_value = response(status=302, Location="https://other.invalid")
            self.assertIsNone(files.mirror_record("111-test")[0])
            self.assertEqual(s.get.call_count, 2)
        for change in [
            ("111-test", "111-other"),
            ("9787121432408", "9787121432400"),
            ("PDF", "EXE"),
            (TITLE, "https://other.invalid"),
            (BY, ""),
        ]:
            with self.assertRaises(files.Failure):
                files.mirror_metadata(
                    BeautifulSoup(html.replace(*change), "html.parser"), "111-test"
                )

    def test_private_reader_pins_confirmed_fields_without_resending_url(self):
        from findall.tasks import Books

        url = "https://annas-archive.is/books/111-test"
        j = self.job()
        j.selected = dict(
            title=TITLE,
            author=BY,
            kind="mirror_record",
            isbn="9787121432408",
            edition="EPUB",
        )
        engine = Mock()
        engine.search.return_value = result("invalid", "test ended")
        books = Books(engine, None)
        books.cascade = self.c
        self.addCleanup(books.sources.pool.shutdown)
        self.addCleanup(books.sources.domestic.shutdown)
        with patch.object(files, "mirror_record") as meta:
            books.run(j, url)
            meta.assert_not_called()
        engine.search.assert_called_once_with(TITLE + " " + BY + " 9787121432408 EPUB")
        self.assertTrue(j.metrics["mirror_record"])

    def test_mirror_record_rejects_arbitrary_hosts_and_paths(self):
        with patch.object(files, "session") as factory:
            for page in ("../test", "123-hello%2f", "123-x?key=other", "/books/11"):
                self.assertIsNone(files.mirror_record(page)[0])
            for url in (
                "https://annas-archive.is.other/books/11-test",
                "https://annas-archive.is:8080/books/11-test",
                "https://annas-archive.is/books/111/../admin",
            ):
                self.assertEqual(self.c.direct(self.job(), url)["state"], "invalid")
            job = self.job()
            job.stored_only = True
            self.assertEqual(
                self.c.direct(job, "https://annas-archive.is/books/111-test")["state"],
                "retry",
            )
            factory.assert_not_called()
