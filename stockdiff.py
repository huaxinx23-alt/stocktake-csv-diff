#!/usr/bin/env python3
"""Compare expected and counted physical pieces, without writing inventory."""
import argparse
import csv
import io
import os
import json
import re
import sys
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile
from itertools import chain
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

ALIASES = {
    "warehouse": {"仓库", "warehouse"},
    "sku": {"sku", "SKU编码", "商品编码"},
    "book": {"账面数", "账面数量", "expected", "book"},
    "count": {"实盘数", "实盘数量", "counted", "count"},
}
FIELDS = ("仓库", "SKU", "账面数", "实盘数", "差额", "状态")

def header_key(value):
    return value.strip().lstrip("\ufeff").casefold()


def _unique_pairs(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"规则字段重复：{key!r}")
        fields[key] = value
    return fields


def load_profile(path):
    try:
        with path.open(encoding="utf-8-sig") as source:
            raw = json.load(source, object_pairs_hook=_unique_pairs)
        if (not isinstance(raw, dict) or set(raw) != {"version", "book", "count"}
                or type(raw["version"]) is not int or raw["version"] != 1):
            raise ValueError("须包含 version: 1、book 和 count")
        profile = {}
        required = {"warehouse", "sku", "quantity"}
        for role, label in (("book", "账面表"), ("count", "实盘表")):
            entry = raw[role]
            if not isinstance(entry, dict) or set(entry) != {"headers", "columns"}:
                raise ValueError(f"{label}规则须包含 headers 和 columns")
            names, columns = entry["headers"], entry["columns"]
            if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                raise ValueError(f"{label} headers 须为表头名称列表")
            expected = [header_key(n) for n in names]
            if len(expected) < 3 or "" in expected or len(set(expected)) != len(expected):
                raise ValueError(f"{label} headers 须为不重复的非空列名")
            if (not isinstance(columns, dict) or set(columns) != required
                    or not all(isinstance(n, str) for n in columns.values())):
                raise ValueError(f"{label} columns 须指定 warehouse、sku 和 quantity")
            mapping = {key: header_key(n) for key, n in columns.items()}
            if len(set(mapping.values())) != len(required) or set(mapping.values()) - set(expected):
                raise ValueError(f"{label}映射须指向三个不同的已声明表头")
            profile[role] = (set(expected), mapping)
        return profile
    except (OSError, ValueError) as exc:
        raise ValueError(f"导入规则 {path.name}：{exc}") from exc


def mapped_fields(header, kind, profile):
    if profile is not None:
        expected, mapping = profile
        actual = set(header)
        if len(actual) != len(header):
            raise ValueError("当前表头有重复列，无法应用导入规则")
        if actual != expected:
            show = lambda keys: "、".join(repr(k) for k in sorted(keys)) or "无"
            raise ValueError(f"表头与导入规则不一致：缺少 {show(expected - actual)}；新增 {show(actual - expected)}")
        return {"warehouse": header.index(mapping["warehouse"]), "sku": header.index(mapping["sku"]),
                kind: header.index(mapping["quantity"])}
    fields = {}
    for key in ("warehouse", "sku", kind):
        matches = [i for i, value in enumerate(header) if value in {v.casefold() for v in ALIASES[key]}]
        if len(matches) != 1:
            raise ValueError(f"必须恰好有一个 {key} 列，可用列名：{'、'.join(sorted(ALIASES[key]))}")
        fields[key] = matches[0]
    return fields


def read_rows(path, kind, encoding, profile=None, *, padded_keys=None):
    try:
        raw = path.open(encoding=encoding, newline="")
    except OSError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    with raw:
        reader = csv.reader(raw, strict=True)
        try:
            header = next(reader, None)
            if not header:
                raise ValueError("缺少表头")
            header = [header_key(v) for v in header]
            fields = mapped_fields(header, kind, profile)
            found = {}
            for row in reader:
                if not any(v.strip() for v in row):
                    continue
                if len(row) != len(header):
                    raise ValueError("列数与表头不一致")
                raw_key = row[fields["warehouse"]], row[fields["sku"]]
                wh, sku = (value.strip() for value in raw_key)
                qty = row[fields[kind]].strip()
                if not wh or not sku:
                    raise ValueError("仓库和 SKU 不能为空")
                pair = (wh, sku)
                if pair in found:
                    raise ValueError(f"重复的仓库 + SKU：{wh!r} / {sku!r}，请先核对是否重复记账")
                if padded_keys is not None and raw_key != pair:
                    padded_keys[pair] = raw_key
                if kind == "count" and qty == "":
                    found[pair] = None
                elif not re.fullmatch(r"[0-9]{1,15}", qty):
                    raise ValueError("数量必须是 0 到 999999999999999 之间的整件数（实盘允许留空）")
                else:
                    found[pair] = int(qty)
            return found
        except (ValueError, csv.Error) as exc:
            raise ValueError(f"{path.name}，第 {max(reader.line_num, 1)} 行附近：{exc}") from exc

def warehouse_notices(book, count):
    """Name whole warehouses seen on one side, without guessing aliases."""
    left = Counter(warehouse for warehouse, _ in book)
    right = Counter(warehouse for warehouse, _ in count)
    for label, here, other in (("账面表", left, right), ("实盘表", right, left)):
        unique = sorted(here.keys() - other.keys())
        if unique:
            details = "，".join(f"{name!r}（{here[name]} 行）" for name in unique[:10])
            if len(unique) > 10:
                rest = unique[10:]
                details += f"，另有 {len(rest)} 个名称（{sum(here[name] for name in rest)} 行）"
            yield f"仅出现在{label}的仓库：{details}。请核对名称或确认是否漏导，未自动合并。"


def reconcile(book, count):
    for wh, sku in sorted(book.keys() | count.keys()):
        key = (wh, sku)
        expected, observed = book.get(key), count.get(key)
        if observed is None:
            status, delta = ("未盘" if key in book else "账面无记录且未盘"), None
        elif expected is None:
            status, delta = "账面无记录", None
        else:
            delta = observed - expected
            status = "盘盈" if delta > 0 else "盘亏" if delta < 0 else "一致"
        yield wh, sku, expected, observed, delta, status

def spreadsheet_text(value):
    """Neutralize common spreadsheet formula prefixes in free-text cells."""
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")) else value


# Minimal, single-sheet SpreadsheetML. All free text is stored as text cells.
_SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml"
_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_ESCAPED_XLSX = re.compile(r"_(?=x[0-9a-fA-F]{4}[_\r])|\r")


def xlsx_bytes(rows):
    if len(rows) > 1_048_575:
        raise ValueError("数据超过 Excel 单工作表行数上限，请改用 CSV")
    sheet = ET.Element("worksheet", xmlns=_SHEET)
    cols = ET.SubElement(sheet, "cols")
    for pos, width in enumerate((18, 24, 16, 16, 16, 24), 1):
        ET.SubElement(cols, "col", min=str(pos), max=str(pos), width=str(width), customWidth="1")
    data = ET.SubElement(sheet, "sheetData")
    for number, values in enumerate(chain((FIELDS,), rows), 1):
        row = ET.SubElement(data, "row", r=str(number))
        for column, value in zip("ABCDEF", values):
            if value is None:
                continue
            addr = column + str(number)
            if isinstance(value, int):
                ET.SubElement(ET.SubElement(row, "c", r=addr, t="n"), "v").text = str(value)
            else:
                if _ILLEGAL_XML.search(value) or len(value.encode("utf-16-le")) // 2 > 32767:
                    raise ValueError(f"单元格 {addr} 含 Excel 不支持的字符或长度，请核对输入")
                cell = ET.SubElement(row, "c", r=addr, t="inlineStr")
                text = ET.SubElement(ET.SubElement(cell, "is"), "t")
                text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                # XML normalizes raw CR to LF. Also shield literal escape prefixes,
                # including when a CR escape supplies their closing underscore.
                text.text = _ESCAPED_XLSX.sub(
                    lambda match: "_x000D_" if match[0] == "\r" else "_x005F_", value
                )
    ET.SubElement(sheet, "autoFilter", ref=f"A1:F{len(rows) + 1}")
    parts = {
        "[Content_Types].xml": (
            f'<Types xmlns="{_TYPES}">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{_MIME}.sheet.main+xml"/>'
            f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{_MIME}.worksheet+xml"/>'
            '</Types>'
        ),
        "_rels/.rels": (
            f'<Relationships xmlns="{_PKG}"><Relationship Id="rId1" '
            f'Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            f'<workbook xmlns="{_SHEET}" xmlns:r="{_REL}"><sheets>'
            '<sheet name="对账" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            f'<Relationships xmlns="{_PKG}"><Relationship Id="rId1" '
            f'Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
        ),
        "xl/worksheets/sheet1.xml": ET.tostring(sheet, encoding="utf-8", xml_declaration=True),
    }
    out = io.BytesIO()
    with ZipFile(out, "w", compression=ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return out.getvalue()


def publish_report(path, content):
    """Close the staged report before making its final name visible."""
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".stockdiff-", suffix=".tmp", delete=False) as target:
            temporary_path = Path(target.name)
            target.write(content)
        if os.name == "nt":
            # Windows rename fails if the destination exists.
            os.rename(temporary_path, path)
        else:
            # POSIX rename may overwrite the destination, but link cannot.
            try:
                os.link(temporary_path, path)
            except FileExistsError:
                raise
            except OSError as exc:
                raise OSError(f"无法安全保存到 {path}，请尝试选择本地磁盘的其他目录：{exc}") from exc
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError as exc:
                print(f"未能清除临时报告 {temporary_path}：{exc}", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description="按仓库和 SKU 对比账面、实盘 CSV，仅生成核对报告。")
    parser.add_argument("book", type=Path, help="账面 CSV")
    parser.add_argument("count", type=Path, help="实盘 CSV")
    parser.add_argument("-o", "--output", type=Path, required=True, help="报告路径（.xlsx 为 Excel，其余为 CSV），不覆盖已存在文件")
    parser.add_argument("--exceptions-only", action="store_true", help="只输出盘盈、盘亏、未盘或账面无记录；汇总仍统计全部")
    parser.add_argument("--profile", type=Path, help="可选 JSON 导入规则；表头变化时停止")
    for name in ("book", "count"):
        parser.add_argument("--" + name + "-encoding", choices=("utf-8-sig", "gb18030"), default="utf-8-sig")
    args = parser.parse_args(argv)
    try:
        profile = load_profile(args.profile) if args.profile else {}
        if (profile and profile["book"][1]["quantity"] == profile["count"][1]["quantity"]
                and args.book.samefile(args.count)):
            raise ValueError("账面和实盘不能使用同一文件的同一数量列。请选择另一份文件或映射到不同数量列。")
        book_padding, count_padding = {}, {}
        book = read_rows(args.book, "book", args.book_encoding, profile.get("book"), padded_keys=book_padding)
        count = read_rows(args.count, "count", args.count_encoding, profile.get("count"), padded_keys=count_padding)
        if not book and not count:
            raise ValueError("两份文件都没有数据行")
        rows = list(reconcile(book, count))
        report_rows = [row for row in rows if row[-1] != "一致"] if args.exceptions_only else rows
        # Validate and serialize completely before creating the output.
        if args.output.suffix.lower() == ".xlsx":
            content = xlsx_bytes(report_rows)
        else:
            out = io.StringIO(newline="")
            writer = csv.writer(out)
            writer.writerow(FIELDS)
            exported_keys = set()
            for wh, sku, expected, observed, delta, status in report_rows:
                key = spreadsheet_text(wh), spreadsheet_text(sku)
                if key in exported_keys:
                    raise ValueError("不同的仓库和 SKU 组合在 CSV 中会显示相同，请改用 .xlsx 输出")
                exported_keys.add(key)
                writer.writerow((*key, expected, observed, delta, status))
            content = out.getvalue().encode("utf-8-sig")
        publish_report(args.output, content)
    except (OSError, ValueError) as exc:
        print(f"未能生成报告：{exc}", file=sys.stderr)
        return 2
    if args.output.suffix.lower() in {".xls", ".xlsm", ".xlsb", ".xslx"}:
        print("提醒：报告实际为 CSV，不是 Excel 工作簿。需要工作簿时，请用 .xlsx 重新导出；不要只改文件名。", file=sys.stderr)
    summary = Counter(row[-1] for row in rows)
    coverage = f"共 {len(rows)} 行"
    if args.exceptions_only:
        coverage = f"核对 {len(rows)} 行，输出 {len(report_rows)} 条待核对记录"
    print(f"已生成 {args.output}：{coverage}；" + "、".join(f"{k} {v}" for k, v in sorted(summary.items())))
    padding_mismatches = sum(
        key in book and key in count and book_padding.get(key, key) != count_padding.get(key, key)
        for key in book_padding.keys() | count_padding.keys()
    )
    if padding_mismatches:
        print(f"提醒：{padding_mismatches} 个仓库 + SKU 组合仅去掉首尾空白后才匹配，请核对原表。", file=sys.stderr)
    for notice in warehouse_notices(book, count):
        print(notice, file=sys.stderr)
    return 0

def cli_entry():
    # Windows pipes often inherit an ANSI code page. Emit UTF-8 diagnostics
    # when redirected, without changing the encoding of an interactive console.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    return main()


if __name__ == "__main__":
    raise SystemExit(cli_entry())
