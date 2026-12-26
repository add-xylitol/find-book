"""The managed cache may discard verified, reproducible copies only."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import errno
import os
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from findall import acquire, edition, file_store as store
from findall.tasks import Job


class StoredBooks(TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.dir / "downloads"
        self.out = self.root / "out"
        self.item = dict(
            title="A Small Story",
            ref="edition",
            kind="private_file",
            source="book",
            note="Test Writer",
        )
        src = self.dir / "input.epub"
        edition.epub(
            dict(
                title=self.item["title"],
                author="Test Writer",
                lang="en",
                ref="urn:example",
                chapters=[
                    dict(
                        name="Chapter " + str(i),
                        body=["A test with a few words for the reader. " * 20],
                    )
                    for i in range(6)
                ],
            ),
            src,
        )
        self.raw = src.read_bytes()

    def register(self, q="A Small Story"):
        return store.register(
            q,
            self.raw,
            "EPUB",
            self.item,
            dict(title=self.item["title"], reflow=True),
            self.root,
        )

    def paths(self, item):
        return {f["format"]: self.out / Path(f["path"]).name for f in item["files"]}

    def expire(self):
        for f in self.out.glob("*"):
            os.utime(f, (1, 1))

    def test_repeated_alias_keeps_original_inode_and_one_rendition(self):
        files = self.paths(self.register())
        first = files["EPUB"].stat().st_ino
        other = self.paths(self.register("A Small Story Test Writer"))
        self.assertEqual(first, other["EPUB"].stat().st_ino)
        self.assertEqual(files, other)
        self.assertEqual(len(list(self.out.glob("*.pdf"))), 1)

    def test_purge_restores_without_second_network_request(self):
        files = self.paths(self.register())
        self.expire()
        self.assertTrue(hasattr(store, "cleanup"))
        store.cleanup(self.root)
        self.assertFalse(files["PDF"].exists())
        self.assertEqual(self.raw, files["EPUB"].read_bytes())
        cached = store.lookup("A Small Story", self.root)
        with ThreadPoolExecutor(3) as pool:
            jobs = list(
                pool.map(lambda i: store.restore(cached, Job(), self.root), range(3))
            )
        for j in jobs:
            self.assertEqual(self.paths(j), files)
        self.assertTrue(files["PDF"].is_file())
        self.assertEqual(len(list(self.out.glob("*.pdf"))), 1)

    def test_protect_recent_and_missing_source(self):
        files = self.paths(self.register())
        self.assertTrue(hasattr(store, "cleanup"))
        store.cleanup(self.root)
        self.assertTrue(files["PDF"].is_file())
        self.expire()
        files["EPUB"].write_bytes(b"bad")
        store.cleanup(self.root)
        self.assertTrue(files["PDF"].is_file())

    def test_original_pdf_not_eligible_for_cleanup(self):
        generated = self.paths(self.register())["PDF"]
        spec = dict(title=self.item["title"])
        store.register(
            "A Small Story PDF",
            generated.read_bytes(),
            "PDF",
            self.item,
            spec,
            self.root,
        )
        self.expire()
        self.assertTrue(hasattr(store, "cleanup"))
        store.cleanup(self.root)
        self.assertTrue(generated.exists())

    def test_space_failure_does_not_use_client_quota(self):
        cascade = Mock()
        from threading import RLock

        cascade.transfer_lock = RLock()
        cascade.blocked.return_value = False
        cascade.transfer.return_value = {"status": "error"}
        with (
            patch.object(store, "lookup", return_value=None),
            patch("shutil.disk_usage", return_value=Mock(free=0)),
        ):
            j = Job()
            self.assertIsNone(
                acquire.deliver(
                    cascade,
                    j,
                    dict(title="A Small Story"),
                    "A Small Story",
                    dict(url="test", extension="PDF"),
                )
            )
            cascade.transfer.assert_not_called()
            self.assertEqual(j.metrics["acquire_issue"], "storage")

    def test_hard_limit_refuses_growth_and_leaves_existing_file(self):
        files = self.paths(self.register())
        with patch.object(store, "LIMIT", 1):
            self.assertEqual(self.paths(self.register("same content")), files)
            with self.assertRaises(OSError) as caught:
                store.register(
                    "another query",
                    self.raw + b"\n",
                    "EPUB",
                    self.item,
                    dict(title=self.item["title"]),
                    self.root,
                )
            self.assertEqual(caught.exception.errno, errno.ENOSPC)
        self.assertEqual(files["EPUB"].read_bytes(), self.raw)

    def legacy_pair(self):
        pair = self.register()
        files = self.paths(pair)
        for entry in pair["files"]:
            entry.pop("derived_from", None)
        files["EPUB"].with_suffix(".rendition.json").unlink()
        store.write_meta(
            files["PDF"].with_suffix(".pdf.json"),
            next(f for f in pair["files"] if f["format"] == "PDF"),
        )
        store.write_meta(self.root / (store.key(self.item["title"]) + ".json"), pair)
        self.expire()
        return files

    def test_legacy_pair_checked_before_migration(self):
        files = self.legacy_pair()
        from findall.ops import compact_books as comp

        self.assertTrue(comp.migrate(self.root, apply=False)["eligible"])
        self.assertTrue(files["PDF"].exists())
        stats = comp.migrate(self.root, apply=True)
        self.assertEqual(stats["removed_files"], 1)
        self.assertFalse(files["PDF"].exists())
        self.assertTrue(files["EPUB"].exists())
        self.assertFalse(comp.migrate(self.root, apply=True)["removed_files"])
        rebuilt = store.restore(
            store.lookup(self.item["title"], self.root), Job(), self.root
        )
        self.assertEqual(set(self.paths(rebuilt)), {"EPUB", "PDF"})

    def test_failed_rebuild_never_evicts(self):
        files = self.legacy_pair()
        from findall.ops import compact_books as comp

        with patch.object(store, "inspect", side_effect=ValueError("unknown")):
            self.assertFalse(comp.migrate(self.root, apply=True)["removed_files"])
        self.assertTrue(files["PDF"].is_file())

    def test_pin_standalone_pdf_if_also_referenced_by_another_record(self):
        files = self.legacy_pair()
        other = store.lookup(self.item["title"], self.root)
        other["files"] = [f for f in other["files"] if f["format"] == "PDF"]
        store.write_meta(self.root / (store.key("other") + ".json"), other)
        from findall.ops import compact_books as comp

        self.assertFalse(comp.migrate(self.root, apply=True)["removed_files"])
        self.assertTrue(files["PDF"].is_file())

    def test_same_provider_copy_recheck_under_new_query(self):
        self.register()
        self.assertTrue(hasattr(store, "original"))
        self.assertEqual(store.original("edition", "EPUB", self.root), self.raw)
        self.assertIsNone(store.original("edition", "PDF", self.root))
        self.assertIsNone(store.original("other", "EPUB", self.root))
