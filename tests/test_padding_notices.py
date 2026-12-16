import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class PaddingNoticesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.book, self.count, self.report = (folder / name for name in ("book.csv", "count.csv", "report.csv"))

    def run_cli(self, books, counts, *flags):
        for path, header, rows in ((self.book, "book", books), (self.count, "count", counts)):
            with path.open("w", encoding="utf-8-sig", newline="") as f:
                csv.writer(f).writerows([("warehouse", "sku", header), *rows])
        before = self.book.read_bytes(), self.count.read_bytes()
        p = subprocess.run([sys.executable, str(ROOT / "stockdiff.py"), str(self.book), str(self.count),
                            "-o", str(self.report), *flags], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(before, (self.book.read_bytes(), self.count.read_bytes()))
        return p

    def rows(self):
        with self.report.open(encoding="utf-8-sig", newline="") as f:
            return list(csv.reader(f))[1:]

    def test_padding_mismatches_are_reported_even_with_no_exceptions(self):
        p = self.run_cli([("A", "00017", 10), ("B", "00018", 7), ("C", "00019 ", 2)],
                         [("A", "00017\u00a0", 10), ("B\u3000", "00018", 7), ("C", "00019 ", 2)],
                         "--exceptions-only")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("一致 3", p.stdout)
        self.assertIn("2 个仓库 + SKU 组合仅去掉首尾空白后才匹配", p.stderr)
        self.assertNotIn("00017", p.stderr)
        self.assertEqual(self.rows(), [])

    def test_identical_padding_and_internal_space_are_not_warned(self):
        p = self.run_cli([("A ", "00 017", 10)], [("A ", "00017", 7)])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stderr, "")
        self.assertEqual({r[1]: r[-1] for r in self.rows()},
                         {"00 017": "未盘", "00017": "账面无记录"})

    def test_duplicate_after_trimming_is_still_rejected(self):
        p = self.run_cli([("A", "00017", 10), ("A", "00017\u00a0", 10)], [("A", "00017", 10)])
        self.assertEqual(p.returncode, 2)
        self.assertIn("重复的仓库 + SKU", p.stderr)
        self.assertFalse(self.report.exists())
