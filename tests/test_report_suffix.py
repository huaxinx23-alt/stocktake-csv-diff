import csv
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


class ReportSuffixTests(unittest.TestCase):
    def test_warning_for_excel_looking_csv_preserves_outputs(self):
        cli = Path(__file__).resolve().parents[1] / "stockdiff.py"
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            book, count = base / "b.csv", base / "c.csv"
            book_bytes = b"warehouse,sku,book\nW,00017,10\n"
            count_bytes = b"warehouse,sku,count\nW,00017,7\n"
            book.write_bytes(book_bytes)
            count.write_bytes(count_bytes)
            for name in ("report.xls", "report.XLSM", "report.xlsb", "report.xslx",
                         "report.CSV", "report.XLSX", "report.dat", "report"):
                with self.subTest(name=name):
                    target = base / name
                    args = [sys.executable, str(cli), str(book), str(count), "-o", str(target)]
                    result = subprocess.run(args, capture_output=True, encoding="utf-8")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    warning = target.suffix.lower() in {".xls", ".xlsm", ".xlsb", ".xslx"}
                    self.assertEqual(bool(result.stderr), warning, result.stderr)
                    if warning:
                        self.assertIn(".xlsx 重新导出", result.stderr)
                    self.assertEqual(zipfile.is_zipfile(target), name.endswith("XLSX"))
                    if not name.endswith("XLSX"):
                        with target.open(encoding="utf-8-sig", newline="") as stream:
                            self.assertEqual(list(csv.reader(stream))[1:],
                                             [["W", "00017", "10", "7", "-3", "盘亏"]])
                    before = target.read_bytes()
                    refused = subprocess.run(args, capture_output=True, encoding="utf-8")
                    self.assertEqual(refused.returncode, 2, refused.stderr)
                    self.assertNotIn("实际为 CSV", refused.stderr)
                    self.assertEqual(target.read_bytes(), before)
            self.assertEqual(book.read_bytes(), book_bytes)
            self.assertEqual(count.read_bytes(), count_bytes)
