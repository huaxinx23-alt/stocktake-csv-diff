import csv
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]


class XlsxTextTests(unittest.TestCase):
    def test_line_break_variants_and_literal_escape_sequences(self):
        values = [
            ("A\rB", "A_x000D_B", -3),
            ("A\nB", "A\nB", 2),
            ("A\r\nB", "A_x000D_\nB", 1),
            ("A_x000D_B", "A_x005F_x000D_B", 0),
            ("A_x000D_x000A_B", "A_x005F_x000D_x005F_x000A_B", 2),
            ("A_x000D\rB", "A_x005F_x000D_x000D_B", -2),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            book, count, report = (folder / name for name in ("book.csv", "count.csv", "report.xlsx"))
            for path, header, add in ((book, "book", False), (count, "count", True)):
                with path.open("w", newline="", encoding="utf-8") as f:
                    writer = csv.writer(f)
                    writer.writerow(("warehouse", "sku", header))
                    writer.writerows(("W\rZ", sku, 10 + delta if add else 10) for sku, _, delta in values)
            before = (book.read_bytes(), count.read_bytes())
            result = subprocess.run([sys.executable, str(ROOT / "stockdiff.py"), str(book), str(count),
                                     "-o", str(report)], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(before, (book.read_bytes(), count.read_bytes()))
            with ZipFile(report) as archive:
                sheet = archive.read("xl/worksheets/sheet1.xml")

            self.assertNotIn(b"\r", sheet)
            rows = ET.fromstring(sheet).findall(".//{*}row")[1:]
            self.assertEqual(len(rows), len(values))
            actual = {}
            for row in rows:
                self.assertEqual(row[0].findtext(".//{*}t"), "W_x000D_Z")
                self.assertEqual(row[1].attrib["t"], "inlineStr")
                actual[row[1].findtext(".//{*}t")] = int(row[4].findtext("{*}v"))
            self.assertEqual(actual, {encoded: delta for _, encoded, delta in values})

            def decode(encoded):
                return re.sub(r"_x([0-9a-fA-F]{4})_", lambda token: chr(int(token[1], 16)), encoded)
            self.assertEqual({decode(k): v for k, v in actual.items()}, {sku: d for sku, _, d in values})
