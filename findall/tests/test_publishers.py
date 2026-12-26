"""End-to-end catalogue tests, using a local PDF fixture and no Internet."""

from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from findall import delivery, public_files, public_supply as ps, publishers
from findall.engine import Engine, FMT
from findall.ops import open_worker
from findall.tasks import Books, Job

NUMBER = -2000107
TITLE = "Human and Machine Consciousness"
ISBN = "9781783743001"
DOI = "10.11647/obp.0107"
LICENSE = "https://creativecommons.org/licenses/by/4.0/"


def fixture(title=TITLE, doi=DOI, isbn=ISBN, rights=LICENSE, pages=15):
    import pymupdf as fitz

    with fitz.open() as doc:
        for i in range(pages):
            page = doc.new_page()
            page.insert_text(
                (36, 80),
                "\n".join([title, doi, isbn, rights]) if not i else f"Test chapter {i}",
            )
        return doc.tobytes()


class PublisherTest(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(ps, "ROOT", self.root / "shared"))
        self.enterContext(patch.object(delivery, "CACHE", self.root / "local"))
        self.b = publishers.book(NUMBER)
        self.books = Books(Engine(), None, public=True)
        self.addCleanup(self.books.engine.cache.db.close)
        self.addCleanup(self.books.sources.domestic.shutdown)
        self.addCleanup(self.books.sources.pool.shutdown)
        self.books.sources.get = lambda *a: ([], "live")

    def search(self, q, selected=None):
        job = Job()
        job.selected = selected
        self.books.run(job, q)
        return job.answer

    def test_catalog_has_one_match_per_full_title_and_isbn(self):
        for n, row in publishers.CATALOG.items():
            for text in (row["full"], row["isbn"]):
                self.assertEqual([x["number"] for x in ps.candidates(text)], [n], text)
        self.assertIsNone(FMT.search("Plato's Republic"))
        self.assertIsNone(FMT.search("Mobilities"))
        self.assertEqual(FMT.search("诗经EPUB")[0], "EPUB")

    def test_only_explicit_and_compatible_queries(self):
        for q in (
            TITLE,
            TITLE + " David Gamez",
            "David Gamez " + TITLE,
            "ISBN: 978-1-78374-300-1",
            DOI,
            self.b["ref"],
        ):
            self.assertEqual(ps.candidates(q), [self.b], q)
        for q in (
            "Middlemarch",
            TITLE + " 中文版",
            TITLE + " EPUB",
            TITLE + " Bob",
            TITLE + " 另一个译本",
            TITLE + " 9781783743002",
        ):
            self.assertFalse(publishers.candidates(q), q)
        self.assertEqual(self.search(ISBN[:-1] + "2")["state"], "invalid")
        self.assertEqual(self.search(TITLE + " EPUB")["state"], "missing")

    def test_distinct_volumes_require_choice(self):
        q = "Vertical Readings in Dante's Comedy"
        prompt = self.search(q)
        self.assertEqual(prompt["state"], "confirm")
        self.assertEqual(len(prompt["items"]), 3)
        selected = prompt["items"][1]
        with patch.object(ps.supply, "get", return_value=(None, "offline")) as lookup:
            self.assertEqual(self.search(q, selected)["state"], "retry")
            lookup.assert_called_once_with(selected["catalog_id"])

    def test_validate_whole_edition(self):
        pdf = fixture()
        self.assertEqual(publishers.inspect(pdf, self.b), (pdf, 15))
        for invalid in [
            b"<html>login</html>",
            pdf[:-50],
            fixture(doi=DOI + "1"),
            fixture(doi=DOI + ".12"),
            fixture(title="Another Book"),
            fixture(isbn="9781783743002"),
            fixture(rights=LICENSE.replace("/by/", "/by-nc/")),
            fixture(pages=14),
        ]:
            with self.assertRaises(ValueError):
                publishers.inspect(invalid, self.b)

    def test_fallback_and_verified_packet(self):
        pdf = fixture()
        with (
            patch("findall.publisher_cache.cached", return_value=None),
            patch(
                "findall.publisher_cache.from_archive", return_value=b"<html>no</html>"
            ),
            patch.object(public_files, "read_url", return_value=pdf) as route,
        ):
            packet = open_worker.generate(NUMBER)
            self.assertEqual(route.call_count, 1)
        files = ps.store(NUMBER, packet)
        self.assertEqual([f["format"] for f in files], ["PDF"])
        for q in (TITLE, ISBN, DOI):
            hit = self.search(q)
            self.assertEqual(hit["state"], "download")
            self.assertEqual(hit["items"][0]["files"], files)
        path, _ = ps.resolve(Path(files[0]["path"]).name)
        self.assertEqual(path.read_bytes(), pdf)
        path.write_bytes(pdf.replace(b"PDF-", b"xxx-", 1))
        self.assertIsNone(ps.cached(NUMBER))

    def test_upload_validation(self):
        pdf = fixture()
        packet = open_worker.packet(NUMBER, pdf, b"", 15)
        for bad in (
            packet.replace(ISBN.encode(), b"9781783743002"),
            packet.replace(DOI.encode(), b"10.11647/obp.0108"),
            packet[:-50],
            open_worker.packet(NUMBER, pdf, b"unexpected epub", 15),
            open_worker.packet(NUMBER, pdf, b"", 5),
        ):
            with self.assertRaises(ValueError):
                ps.store(NUMBER, bad)
        self.assertFalse(ps.cached(NUMBER))
        with self.assertRaises(ValueError):
            ps.store(1, packet.replace(str(NUMBER).encode(), b"1", 1))

    def test_private_cache_and_alias(self):
        with patch.object(
            publishers, "original", return_value=(fixture(), 15)
        ) as fetch:
            for i, q in enumerate((TITLE + " PDF", ISBN)):
                job = Job()
                result = public_files.direct(q, job, self.books.engine.search(q))
                self.assertEqual(result["state"], "download")
                self.assertEqual(
                    job.metrics.get("file_origin"), "cache" if i else "network"
                )
                self.assertEqual(len(result["items"][0]["files"]), 1)
            fetch.assert_called_once()

    def test_publication_shares_only_an_identical_source(self):
        from findall import publisher_cache as archive

        raw = fixture()
        original = self.root / "archive.pdf"
        with (
            patch.object(publishers, "original", return_value=(raw, 15)),
            patch.object(archive, "path_for", return_value=original),
        ):
            for subdir, data in (("same", raw), ("different", raw + b"other")):
                root = self.root / subdir
                root.mkdir()
                original.unlink(missing_ok=True)
                original.write_bytes(data)
                payload, = publishers.prepare(self.b, Job(), root)
                output = root / "out" / Path(payload["path"]).name
                self.assertEqual(output.read_bytes(), raw)
                self.assertEqual(output.samefile(original), data == raw)
                self.assertEqual(original.read_bytes(), data)

    def test_validated_resume_rejects_wrong_range_or_file(self):
        import hashlib
        from unittest.mock import MagicMock
        from findall import publisher_cache as archive

        raw = fixture()
        cut = len(raw) // 2
        meta = dict(
            record="555",
            size=len(raw),
            checksum="sha256:" + hashlib.sha256(raw).hexdigest(),
        )
        self.enterContext(patch.object(archive, "ROOT", self.root))
        self.enterContext(patch.object(archive, "entry", return_value=meta))
        part = archive.path_for(meta).with_suffix(".part")
        part.write_bytes(raw[:cut])
        req = MagicMock()
        res = req.return_value.__enter__.return_value
        res.status_code = 206
        res.headers = {
            "Content-Range": "bytes 0-2/3",
            "Content-Length": str(len(raw) - cut),
        }
        with patch.object(archive.requests, "get", req):
            with self.assertRaisesRegex(ValueError, "range"):
                archive.from_archive(self.b, len(raw), None)
            self.assertEqual(part.read_bytes(), raw[:cut])
            res.headers["Content-Range"] = f"bytes {cut}-{len(raw) - 1}/{len(raw)}"
            res.iter_content.return_value = [raw[cut:]]
            received = archive.from_archive(self.b, len(raw), None)
            self.assertEqual(
                req.call_args.kwargs["headers"]["Range"], f"bytes={cut}-{len(raw) - 1}"
            )
            self.assertEqual(raw, received)
            self.assertFalse(part.exists())
            part.write_bytes(b"x" * cut)
            with self.assertRaisesRegex(ValueError, "mismatched"):
                archive.from_archive(self.b, len(raw), None)
            self.assertFalse(part.exists())
            self.assertTrue(archive.save(raw, self.b))
            self.assertEqual(archive.cached(self.b, len(raw)), (raw, 15))
            self.assertIsNone(archive.cached(self.b, len(raw) - 1))
