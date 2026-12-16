import contextlib
import errno
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import stockdiff


class PublishTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)
        self.book = self.folder / "book.csv"
        self.count = self.folder / "count.csv"
        self.book.write_text("warehouse,sku,book\nA,001,10\nA,002,2\n", encoding="utf-8")
        self.count.write_text("warehouse,sku,count\nA,001,7\nA,002,3\n", encoding="utf-8")

    def run_cli(self, destination):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return stockdiff.main([str(self.book), str(self.count), "-o", str(destination)])

    def assert_no_stage(self):
        self.assertEqual(list(self.folder.glob(".stockdiff-*.tmp")), [])

    def test_write_or_close_failure_does_not_publish_and_allows_retry(self):
        for suffix in (".csv", ".xlsx"):
            for step in ("write", "close"):
                with self.subTest(suffix=suffix, step=step):
                    destination = self.folder / (step + suffix)

                    @contextlib.contextmanager
                    def stage(*args, **kwargs):
                        with tempfile.NamedTemporaryFile(*args, **kwargs) as actual:
                            class Target:
                                name = actual.name

                                def write(self, data):
                                    if step == "write":
                                        actual.write(data[: len(data) // 2])
                                        raise OSError(errno.ENOSPC, "simulated write failure")
                                    return actual.write(data)
                            yield Target()
                        if step == "close":
                            raise OSError(errno.ENOSPC, "simulated close failure")

                    with patch.object(stockdiff, "NamedTemporaryFile", stage):
                        self.assertEqual(self.run_cli(destination), 2)
                    self.assertFalse(destination.exists())
                    self.assert_no_stage()
                    self.assertEqual(self.run_cli(destination), 0)
                    self.assert_no_stage()
                    if suffix == ".xlsx":
                        with ZipFile(destination) as workbook:
                            self.assertIsNone(workbook.testzip())
                    else:
                        self.assertIn("A,002,2,3,1,盘盈", destination.read_text(encoding="utf-8-sig"))

    def test_competing_report_is_not_replaced(self):
        destination = self.folder / "report.csv"
        method = "rename" if os.name == "nt" else "link"
        publish = getattr(os, method)

        def competing_file(stage, final_path):
            with destination.open("xb") as existing:
                existing.write(b"independent report")
            publish(stage, final_path)

        with patch.object(os, method, competing_file):
            self.assertEqual(self.run_cli(destination), 2)
        self.assertEqual(destination.read_bytes(), b"independent report")
        self.assert_no_stage()

    @unittest.skipIf(os.name == "nt", "Windows publishes by rename instead")
    def test_unsupported_hard_links_fail_without_exposing_partial_file(self):
        destination = self.folder / "report.xlsx"
        with patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "simulated unsupported filesystem")):
            self.assertEqual(self.run_cli(destination), 2)
        self.assertFalse(destination.exists())
        self.assert_no_stage()
