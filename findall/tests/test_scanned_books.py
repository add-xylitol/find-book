"""Only bounded, local evidence may supplement a PDF without searchable text."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pymupdf as fitz

from findall import file_store, inspect_file, recovery
from findall.ops.search_worker import summary
from findall.tasks import Job

TITLE = "越过星河"
AUTHOR = "林南"
TEXT = TITLE + " " + AUTHOR + " " + "这是一页用于验证扫描图像的实际中文内容。" * 4


class ScannedBook(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "input.pdf"
        self.spec = dict(title=TITLE, author_key=AUTHOR, zh=True)
        with fitz.open() as doc:
            doc.set_metadata(dict(title=TITLE, author=AUTHOR))
            pic = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 64, 64), False)
            pic.clear_with(205)
            for _ in range(12):
                page = doc.new_page()
                page.insert_image(page.rect, pixmap=pic)
            doc.save(self.path)

    def test_scanned_book_passes_only_after_reading_local_images(self):
        before = self.path.read_bytes()
        with patch.object(
            inspect_file, "ocr_page", return_value=TEXT, create=True
        ) as ocr:
            self.assertEqual(inspect_file.validate(self.path, self.spec)["pages"], 12)
            self.assertLessEqual(ocr.call_count, 5)
            self.assertTrue(ocr.called)
        self.assertEqual(before, self.path.read_bytes())

    def test_title_and_author_checks_survive_ocr(self):
        with patch.object(inspect_file, "ocr_page", return_value=TEXT, create=True):
            for k, v, code in [
                ("title", "另一本书", "title"),
                ("author_key", "海宁", "author"),
            ]:
                with self.assertRaisesRegex(ValueError, code):
                    inspect_file.validate(self.path, dict(self.spec, **{k: v}))

    def test_ocr_failure_is_not_a_success(self):
        with patch.object(inspect_file, "ocr_page", return_value="", create=True):
            with self.assertRaisesRegex(ValueError, "scan"):
                inspect_file.validate(self.path, self.spec)

    def test_unfinished_pdf_is_not_sent_to_ocr(self):
        self.path.write_bytes(self.path.read_bytes()[:-34])
        with patch.object(
            inspect_file, "ocr_page", return_value=TEXT, create=True
        ) as ocr:
            with self.assertRaisesRegex(ValueError, "unfinished"):
                inspect_file.validate(self.path, self.spec)
            ocr.assert_not_called()

    def test_bounded_reasons_cross_child_worker_and_website(self):
        data = self.path.read_bytes()
        for blob, spec, code in [
            (data[:-34], self.spec, "incomplete_file"),
            (data, dict(title="别的书名"), "wrong_edition"),
            (data, self.spec, "scan_unclear"),
        ]:
            with self.assertRaises(ValueError) as caught:
                file_store.register(
                    TITLE, blob, "PDF", dict(title=TITLE), spec, self.root
                )
            self.assertEqual(getattr(caught.exception, "reason", ""), code)
            j = Job()
            j.metrics.update(
                acquire_issue="invalid_file", client_attempted=True, validation=code
            )
            response = recovery.unresolved(j, {}, "", "")
            answer = summary(response)
            self.assertEqual(answer["reason"], code)
            self.assertEqual(answer["message"], recovery.MESSAGES[code])
            self.assertNotIn(TITLE, json.dumps(answer, ensure_ascii=False))

    def test_never_forward_exception_text(self):
        j = Job()
        j.metrics.update(
            client_attempted=True,
            acquire_issue="invalid_file",
            validation="/Users/example",
        )
        answer = recovery.unresolved(j, {}, "", "")
        self.assertEqual(answer["reason"], "invalid_file")
        self.assertNotIn("private", str(answer))

    def test_unrelated_ocr_text_does_not_validate_by_metadata_alone(self):
        pages = "仅仅有中文文字并不能证明这本图书与对应书名匹配。" * 6
        with patch.object(inspect_file, "ocr_page", return_value=pages, create=True):
            with self.assertRaisesRegex(ValueError, "scan"):
                inspect_file.validate(self.path, self.spec)
