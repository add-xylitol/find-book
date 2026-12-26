"""Same upstream file and two spellings, no network or physical account."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from findall import acquire, cascade, file_store
from findall.tasks import Job


class AccountOverlap(TestCase):
    def setUp(self):
        self.c = cascade.Cascade(SimpleNamespace())
        self.addCleanup(self.c.pool.shutdown)
        self.c.transfer = Mock(return_value={"status": "live", "data": b"book"})
        self.enterContext(patch.object(file_store, "lookup", return_value=None))
        self.first = Event()
        self.release = Event()
        self.register = self.enterContext(
            patch.object(file_store, "register", side_effect=self.check)
        )

    def check(self, q, raw, fmt, item, spec):
        if q == "越过星河":
            self.first.set()
            if not self.release.wait(4):
                raise AssertionError("test timed out")
        if spec.get("author_key") == "海宁":
            raise ValueError("different author")
        return dict(item, files=[{"format": fmt}])

    def run_one(self, q, by="林南", url="client-a", fmt="EPUB"):
        row = {"name": "越过星河", "authors": [by], "url": url, "extension": fmt}
        return acquire.deliver(
            self.c, Job(), {"title": "越过星河", "author": by}, q, row
        )

    def overlap(self, by="林南", **fields):
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.run_one, "越过星河")
            try:
                self.assertTrue(self.first.wait(3))
                other = pool.submit(self.run_one, "越过星河 " + by, by, **fields)
                second = other.result(timeout=3)
            finally:
                self.release.set()
            self.assertEqual(first.result(timeout=3)["state"], "download")
            return second

    def test_alias_joins_only_during_delivery(self):
        self.assertEqual(self.overlap()["state"], "download")
        self.assertEqual(self.c.transfer.call_count, 1)
        self.assertEqual(self.register.call_count, 2)
        # Simulate a later cache miss. Never keep contents beyond outstanding requests.
        self.run_one("越过星河 林南")
        self.assertEqual(self.c.transfer.call_count, 2)

    def test_validate_second_author_independently(self):
        self.assertIsNone(self.overlap(by="海宁"))
        self.assertEqual(self.c.transfer.call_count, 1)

    def test_another_format_needs_own_check(self):
        self.assertEqual(self.overlap(fmt="PDF")["state"], "download")
        self.assertEqual(self.c.transfer.call_count, 2)

    def test_another_copy_keeps_own_identity(self):
        self.assertEqual(self.overlap(url="client-b")["state"], "download")
        self.assertEqual(self.c.transfer.call_count, 2)
