import csv
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "stockdiff.py"

class CsvCollisionTests(unittest.TestCase):
    def test_different_keys_that_serialize_identically_are_blocked(self):
        for keys in (
            (("A", "-A17"), ("A", "'-A17")),
            (("-A", "0017"), ("'-A", "0017")),
        ):
            with self.subTest(keys=keys), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                for name, qty, vals in (
                    ("book.csv", "expected", (10, 4)),
                    ("count.csv", "counted", (7, 6)),
                ):
                    with (root / name).open("w", encoding="utf-8", newline="") as f:
                        writer = csv.writer(f)
                        writer.writerow(("warehouse", "SKU", qty))
                        writer.writerows((*key, val) for key, val in zip(keys, vals))
                args = [sys.executable, str(SCRIPT), str(root / "book.csv"), str(root / "count.csv"), "-o"]
                report = root / "report.csv"
                bad = subprocess.run([*args, str(report)], capture_output=True, encoding="utf-8")
                self.assertEqual(bad.returncode, 2)
                self.assertIn(".xlsx", bad.stderr)
                self.assertFalse(report.exists())
                ok = subprocess.run([*args, str(root / "report.xlsx")], capture_output=True, encoding="utf-8")
                self.assertEqual(ok.returncode, 0, ok.stderr)
