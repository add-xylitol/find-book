"""A topic suggestion must not hide a verified but author-bound match."""

import hashlib
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from findall import choices, discovery, file_store
from findall.tasks import Job


class SavedChoices(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / "out").mkdir()
        data = b"%PDF-1.4" + bytes(788)
        path = self.root / "out" / (hashlib.sha256(data).hexdigest() + ".pdf")
        path.write_bytes(data)
        self.path = path
        doc = dict(
            path="/files/" + path.name, bytes=len(data), format="PDF", name="山河.pdf"
        )
        file_store.write_meta(Path(str(path) + ".json"), doc)
        self.record = dict(
            kind="private_file",
            require_author=True,
            title="山河",
            note="作者甲 · 2012",
            ref="private-origin",
            files=[doc],
        )
        file_store.write_meta(
            self.root / (file_store.key("山河 作者甲") + ".json"), self.record
        )
        (self.root / "torn.json").write_text("{")
        self.enterContext(patch.object(file_store, "ROOT", self.root))
        self.enterContext(
            patch.object(
                file_store, "lookup", partial(file_store.lookup, root=self.root)
            )
        )

    def prompt(self, q, kind="topic"):
        return discovery.present(
            Job(),
            q,
            [discovery.work("山河随笔", "作者乙"), discovery.work("山河", "作者丙")],
            kind,
            "请确认",
            True,
        )

    def test_exact_copy_before_suggestions_never_auto_picks(self):
        self.assertIsNone(file_store.lookup("山河"))
        for intent in ("topic", "clue", "edition"):
            p = self.prompt("《山河》 PDF", intent)
            self.assertEqual(p["state"], "confirm")
            first = p["items"][0]
            self.assertEqual((first["title"], first["author"]), ("山河", "作者甲"))
            self.assertTrue(first["ready"])
            self.assertTrue(file_store.lookup(choices.bound_query("山河 PDF", first)))
            self.assertNotIn("private-origin", str(p))
            self.assertEqual(len(p["items"]), 3)
            for i, row in enumerate(p["items"]):
                self.assertTrue(row["choice"].endswith("." + str(i)))
                self.assertEqual(bool(row.get("ready")), i == 0)

    def test_constraints_wrong_format_or_broken_file_never_offer(self):
        for q in ("山河 EPUB", "山河 作者丙", "山河 英文版", "山河 2011年", "山河集"):
            self.assertNotIn("作者甲", str(self.prompt(q)))
        self.assertNotIn("作者甲", str(self.prompt("山河", "author")))
        self.path.write_bytes(b"%PDF-broken")
        self.assertNotIn("作者甲", str(self.prompt("山河")))
