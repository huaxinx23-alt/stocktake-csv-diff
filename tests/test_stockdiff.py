import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from stockdiff import read_rows, reconcile, spreadsheet_text

ROOT = Path(__file__).resolve().parents[1]

class StockDiffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def source(self, name, data, encoding="utf-8-sig"):
        p = self.folder / name
        p.write_text(data, encoding=encoding)
        return p

    def cli(self, book, count, target, *args, encoding=None):
        return subprocess.run([sys.executable, str(ROOT / "stockdiff.py"), str(book), str(count),
                               "-o", str(target), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="strict",
                              env=None if encoding is None else dict(os.environ, PYTHONIOENCODING=encoding))

    def test_end_to_end(self):
        target = self.folder / "report.csv"
        result = self.cli(ROOT/"examples/book.csv", ROOT/"examples/count.csv", target)
        self.assertEqual(result.returncode, 0, result.stderr)
        with target.open(encoding="utf-8-sig", newline="") as stream:
            rows = {(r["仓库"], r["SKU"]): (r["实盘数"], r["差额"], r["状态"])
                    for r in csv.DictReader(stream)}
        self.assertEqual(rows, {
          ("自发仓","00017"): ("9","-3","盘亏"), ("自发仓","00018"): ("10","2","盘盈"),
          ("自发仓","00019"): ("","","未盘"), ("自发仓","00020"): ("0","-3","盘亏"),
          ("自发仓","00021"): ("2","","账面无记录"), ("自发仓","00022"): ("","","未盘"),
          ("云仓","00017"): ("4","0","一致")})

    def test_exact_identifiers_in_chinese_bom_csv(self):
        book = self.source("book.csv", "仓库,SKU,账面数\n测试仓,0007,5\n测试仓,7,5\n测试仓,9000000000000001,4\n测试仓,9000000000000002,3\n")
        count = self.source("count.csv", "仓库,SKU,实盘数\n测试仓,0007,0\n测试仓,7,5\n测试仓,9000000000000001,3\n测试仓,9000000000000002,\n")
        before = (book.read_bytes(), count.read_bytes())
        out = self.folder / "check.csv"
        self.assertEqual(self.cli(book, count, out).returncode, 0)
        with out.open(encoding="utf-8-sig", newline="") as stream:
            rows = {r["SKU"]: (r["差额"], r["状态"]) for r in csv.DictReader(stream)}
        self.assertEqual(rows, {"0007": ("-5", "盘亏"), "7": ("0", "一致"),
                                "9000000000000001": ("-1", "盘亏"),
                                "9000000000000002": ("", "未盘")})
        self.assertEqual(before, (book.read_bytes(), count.read_bytes()))

    def test_exceptions_only_retains_unresolved_rows(self):
        out = self.folder / "report.csv"
        r = self.cli(ROOT/"examples/book.csv", ROOT/"examples/count.csv", out, "--exceptions-only")
        self.assertEqual(r.returncode, 0, r.stderr)
        with out.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 6)
        self.assertCountEqual([row["状态"] for row in rows],
                              ["盘亏", "盘亏", "盘盈", "未盘", "未盘", "账面无记录"])

    def test_exceptions_only_all_match(self):
        book = self.source("book.csv", "warehouse,sku,book\nA,01,0\n")
        count = self.source("count.csv", "warehouse,sku,count\nA,01,0\n")
        out = self.folder / "report.csv"
        r = self.cli(book, count, out, "--exceptions-only")
        self.assertEqual(r.returncode, 0, r.stderr)
        with out.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, ["仓库", "SKU", "账面数", "实盘数", "差额", "状态"])
            self.assertEqual(list(reader), [])

    def test_xlsx_uses_text_for_identifiers_and_numbers_for_counts(self):
        book = self.source("book.csv", "warehouse,sku,book\n测试仓,0007,5\n测试仓,9000000000000001,3\n测试仓,=1+1,1\n")
        count = self.source("count.csv", "warehouse,sku,count\n测试仓,0007,0\n测试仓,9000000000000001,\n测试仓,=1+1,2\n")
        before = book.read_bytes(), count.read_bytes()
        target = self.folder / "report.xlsx"
        self.assertEqual(self.cli(book, count, target, "--exceptions-only").returncode, 0)
        with ZipFile(target) as pack:
            self.assertIsNone(pack.testzip())
            sheet = ET.fromstring(pack.read("xl/worksheets/sheet1.xml"))
        ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        cells = {c.attrib["r"]: c for c in sheet.findall(".//s:c", ns)}
        for coord, value in (("B2", "0007"), ("B3", "9000000000000001"), ("B4", "=1+1")):
            self.assertEqual(cells[coord].attrib["t"], "inlineStr")
            self.assertEqual(cells[coord].find("s:is/s:t", ns).text, value)
        self.assertFalse(sheet.findall(".//s:f", ns))
        self.assertEqual(cells["D2"].attrib["t"], "n")
        self.assertEqual(cells["D2"].find("s:v", ns).text, "0")
        self.assertEqual(cells["E2"].find("s:v", ns).text, "-5")
        self.assertNotIn("D3", cells)
        self.assertNotIn("E3", cells)
        self.assertEqual(before, (book.read_bytes(), count.read_bytes()))
        first = target.read_bytes()
        self.assertEqual(self.cli(book, count, target).returncode, 2)
        self.assertEqual(first, target.read_bytes())

    def test_xlsx_invalid_xml_text_leaves_no_file(self):
        book = self.source("book.csv", "warehouse,sku,book\nA,00\x001,5\n")
        count = self.source("count.csv", "warehouse,sku,count\n")
        target = self.folder / "report.xlsx"
        self.assertEqual(self.cli(book, count, target).returncode, 2)
        self.assertFalse(target.exists())

    def test_redirected_legacy_encoding_success_and_error(self):
        book = ROOT / "examples/book.csv"
        count = ROOT / "examples/count.csv"
        target = self.folder / "report.xlsx"
        result = self.cli(book, count, target, encoding="cp1252")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已生成", result.stdout)
        with ZipFile(target) as pack:
            self.assertIsNone(pack.testzip())
        invalid = self.source("bad.csv", "仓库,SKU,账面数\nA,01,一\n")
        rejected = self.folder / "rejected.csv"
        result = self.cli(invalid, count, rejected, encoding="cp1252")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("整件数", result.stderr)
        self.assertFalse(rejected.exists())

    def test_warns_if_whole_warehouse_appears_only_on_one_side(self):
        book = self.source("book.csv", "仓库,SKU,账面数\n自发仓,00017,5\n自发仓,00018,2\n云仓,00017,6\n")
        count = self.source("count.csv", "仓库,SKU,实盘数\n自发,00017,5\n云仓,00017,6\n")
        dest = self.folder / "report.csv"
        r = self.cli(book, count, dest, "--exceptions-only", encoding="cp1252")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("仅出现在账面表的仓库：'自发仓'（2 行）", r.stderr)
        self.assertIn("仅出现在实盘表的仓库：'自发'（1 行）", r.stderr)
        self.assertNotIn("云仓", r.stderr)
        with dest.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertCountEqual([row["状态"] for row in rows], ["未盘", "未盘", "账面无记录"])

    def test_no_warehouse_warning_when_names_agree(self):
        r = self.cli(ROOT/"examples/book.csv", ROOT/"examples/count.csv", self.folder/"report.csv")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")

    def test_profile_uses_explicit_physical_stock_after_column_reordering(self):
        profile = ROOT / "examples/import-profile/profile.json"
        book = self.source("reordered.csv", "可售数量,货位仓,实际在库,内部货号\n5,示例东仓,12,00017\n")
        count = self.source("counts.csv", "库区,扫码编号,盘点件数\n示例东仓,00017,9\n")
        before = book.read_bytes(), count.read_bytes(), profile.read_bytes()
        result = self.folder / "review.csv"
        r = self.cli(book, count, result, "--profile", str(profile))
        self.assertEqual(r.returncode, 0, r.stderr)
        with result.open(encoding="utf-8-sig", newline="") as f:
            row = next(csv.DictReader(f))
        self.assertEqual((row["SKU"], row["账面数"], row["实盘数"], row["差额"], row["状态"]),
                         ("00017", "12", "9", "-3", "盘亏"))
        self.assertEqual(before, (book.read_bytes(), count.read_bytes(), profile.read_bytes()))

    def test_profile_blocks_changed_and_duplicate_headers(self):
        demo = ROOT / "examples/import-profile"
        for header, notice in (("货位仓,内部货号,库存数量,可售数量", "实际在库"),
                               ("货位仓,内部货号,实际在库,实际在库", "重复列"),
                               ("货位仓,内部货号,实际在库,可售数量,新增列", "新增列")):
            with self.subTest(header=header):
                book = self.source("changed.csv", header + "\n")
                result = self.folder / "bad.xlsx"
                r = self.cli(book, demo/"count.csv", result, "--profile", str(demo/"profile.json"))
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(notice, r.stderr)
                self.assertFalse(result.exists())

    def test_profile_rejects_duplicate_json_and_ambiguous_mapping(self):
        demo = ROOT / "examples/import-profile"
        spec = json.loads((demo/"profile.json").read_text(encoding="utf-8"))
        spec["book"]["columns"]["sku"] = spec["book"]["columns"]["warehouse"]
        bad = (('{"version":1,"version":1,"book":{},"count":{}}', "字段重复"),
               (json.dumps(spec, ensure_ascii=False), "三个不同"))
        for body, notice in bad:
            with self.subTest(notice=notice):
                profile = self.source("bad.json", body)
                result = self.folder / "bad.csv"
                r = self.cli(demo/"book.csv", demo/"count.csv", result, "--profile", str(profile))
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(notice, r.stderr)
                self.assertFalse(result.exists())

    def test_no_overwrite(self):
        target = self.source("report.csv", "keep")
        result = self.cli(ROOT/"examples/book.csv", ROOT/"examples/count.csv", target)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(target.read_text(encoding="utf-8-sig"), "keep")

    def test_reject_duplicate(self):
        p = self.source("x.csv", "仓库,SKU,账面数\nA,01,4\nA,01,1\n")
        with self.assertRaisesRegex(ValueError, "重复"):
            read_rows(p, "book", "utf-8-sig")

    def test_reject_invalid_and_short_rows(self):
        for body in ("A,01,2.5\n", "A,01,-1\n", "A,01,\n", "A,01\n"):
            with self.subTest(body=body):
                p = self.source("x.csv", "warehouse,sku,expected\n" + body)
                with self.assertRaises(ValueError):
                    read_rows(p, "book", "utf-8-sig")

    def test_quoted_gb18030(self):
        p = self.source("legacy.csv", '仓库,SKU,实盘数\n"仓库,一",001,2\n', "gb18030")
        self.assertEqual(read_rows(p, "count", "gb18030"), {("仓库,一","001"): 2})

    def test_missing_is_not_zero(self):
        result = list(reconcile({("A","01"): 0}, {("A","02"): None}))
        self.assertEqual(result, [("A","01",0,None,None,"未盘"),
                                  ("A","02",None,None,None,"账面无记录且未盘")])

    def test_ambiguous_header(self):
        p = self.source("x.csv", "仓库,warehouse,sku,book\nA,A,01,1\n")
        with self.assertRaisesRegex(ValueError, "恰好"):
            read_rows(p, "book", "utf-8-sig")

    def test_invalid_input_does_not_create_report(self):
        p = self.source("x.csv", "warehouse,sku,expected\nA,A,1\nA,A,2\n")
        out = self.folder / "report.csv"
        self.assertEqual(self.cli(p, ROOT/"examples/count.csv", out).returncode, 2)
        self.assertFalse(out.exists())

    def test_report_text_escaping(self):
        for text in ("=1+1", "+x", "-x", "@x", "＝x"):
            self.assertEqual(spreadsheet_text(text), "'" + text)
        self.assertEqual(spreadsheet_text("00017"), "00017")
