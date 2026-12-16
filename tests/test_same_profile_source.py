import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class SameProfileSourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.book = self.folder / "book.csv"
        self.book.write_text("warehouse,sku,qty,other\nA,00017,10,7\n", encoding="utf-8")
        self.profile = self.folder / "profile.json"
        self.output = self.folder / "report.csv"

    def run_cli(self, count, quantity="QTY"):
        def role(qty):
            return {"headers": ["warehouse", "sku", "qty", "other"],
                    "columns": {"warehouse": "warehouse", "sku": "sku", "quantity": qty}}
        self.profile.write_text(json.dumps({"version": 1, "book": role("qty"), "count": role(quantity)}),
                                encoding="utf-8")
        before = self.book.read_bytes(), count.read_bytes()
        p = subprocess.run([sys.executable, str(ROOT / "stockdiff.py"), str(self.book), str(count),
                            "--profile", str(self.profile), "--exceptions-only", "-o", str(self.output)],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(before, (self.book.read_bytes(), count.read_bytes()))
        return p

    def assert_blocked(self, count):
        p = self.run_cli(count)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("同一数量列", p.stderr)
        self.assertFalse(self.output.exists())

    def rows(self):
        with self.output.open(encoding="utf-8-sig", newline="") as f:
            return list(csv.reader(f))[1:]

    def test_same_file_and_same_quantity_column_is_rejected(self):
        self.assert_blocked(self.book)

    def test_second_hard_link_to_same_file_is_rejected(self):
        alias = self.folder / "alias.csv"
        os.link(self.book, alias)
        self.assert_blocked(alias)

    def test_separate_files_with_identical_content_are_allowed(self):
        count = self.folder / "count.csv"
        count.write_bytes(self.book.read_bytes())
        p = self.run_cli(count)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("一致 1", p.stdout)
        self.assertEqual(self.rows(), [])

    def test_two_distinct_quantity_columns_in_one_file_are_allowed(self):
        p = self.run_cli(self.book, quantity="other")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.rows(), [["A", "00017", "10", "7", "-3", "盘亏"]])
