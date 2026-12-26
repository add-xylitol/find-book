"""Exercise the public launcher with no external API or developer credentials."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from findall import site_library
from findall.__main__ import index_library


class LocalShelfTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.enterContext(patch.object(site_library, "ROOT", self.base))
        self.enterContext(patch.object(site_library, "local_files", {}))
        self.addCleanup(site_library.catalog.cache_clear)

    def test_guides_and_read_only_shelf(self):
        stock = self.base / "stock"
        stock.mkdir()
        self.assertEqual(index_library(stock, None), 2)
        guides = site_library.catalog()[1]["addxylitol"]
        self.assertEqual({b["title"] for b in guides}, {"午后书廊", "The Reading Room"})
        lib = self.base / "books"
        author = lib / "Sample Writer"
        author.mkdir(parents=True)
        paths = []
        for key in ("*.pdf", "*.epub"):
            source = next(stock.glob(key))
            target = author / ("A Small Guide" + source.suffix)
            shutil.copyfile(source, target)
            paths.append(target)
        (author / "ignored.pdf").symlink_to(paths[0])
        (author / "broken.pdf").write_bytes(b"-" * 2048)
        (lib / "Alias").symlink_to(author, target_is_directory=True)
        dest = self.base / "index"
        dest.mkdir()
        self.assertEqual(index_library(dest, lib), 3)
        (book,) = site_library.matches("A Small Guide")
        self.assertEqual(book["author"], "Sample Writer")
        files = site_library.available(book, "A Small Guide")
        self.assertEqual({f["format"] for f in files}, {"PDF", "EPUB"})
        for file in files:
            key = file["path"].split("/")[-1]
            original, _ = site_library.resolve(key)
            self.assertIn(original, paths)
            original.write_bytes(b"x" * file["bytes"])
            self.assertIsNone(site_library.resolve(key))
