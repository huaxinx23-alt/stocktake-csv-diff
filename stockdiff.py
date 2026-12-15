#!/usr/bin/env python3
"""Compare expected and counted physical pieces, without writing inventory."""
import argparse
import csv
import io
import re
import sys
from collections import Counter
from pathlib import Path

ALIASES = {
    "warehouse": {"仓库", "warehouse"},
    "sku": {"sku", "SKU编码", "商品编码"},
    "book": {"账面数", "账面数量", "expected", "book"},
    "count": {"实盘数", "实盘数量", "counted", "count"},
}
FIELDS = ("仓库", "SKU", "账面数", "实盘数", "差额", "状态")

def read_rows(path, kind, encoding):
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
            header = [v.strip().lstrip("\ufeff").casefold() for v in header]
            fields = {}
            for key in ("warehouse", "sku", kind):
                matches = [i for i, value in enumerate(header) if value in {v.casefold() for v in ALIASES[key]}]
                if len(matches) != 1:
                    raise ValueError(f"必须恰好有一个 {key} 列，可用列名：{'、'.join(sorted(ALIASES[key]))}")
                fields[key] = matches[0]
            found = {}
            for row in reader:
                if not any(v.strip() for v in row):
                    continue
                if len(row) != len(header):
                    raise ValueError("列数与表头不一致")
                wh, sku, qty = (row[fields[key]].strip() for key in ("warehouse", "sku", kind))
                if not wh or not sku:
                    raise ValueError("仓库和 SKU 不能为空")
                pair = (wh, sku)
                if pair in found:
                    raise ValueError(f"重复的仓库 + SKU：{wh!r} / {sku!r}，请先核对是否重复记账")
                if kind == "count" and qty == "":
                    found[pair] = None
                elif not re.fullmatch(r"[0-9]{1,15}", qty):
                    raise ValueError("数量必须是 0 到 999999999999999 之间的整件数（实盘允许留空）")
                else:
                    found[pair] = int(qty)
            return found
        except (ValueError, csv.Error) as exc:
            raise ValueError(f"{path.name}，第 {max(reader.line_num, 1)} 行附近：{exc}") from exc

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

def main(argv=None):
    parser = argparse.ArgumentParser(description="按仓库和 SKU 对比账面、实盘 CSV，仅生成核对报告。")
    parser.add_argument("book", type=Path, help="账面 CSV")
    parser.add_argument("count", type=Path, help="实盘 CSV")
    parser.add_argument("-o", "--output", type=Path, required=True, help="报告路径，不覆盖已存在文件")
    parser.add_argument("--exceptions-only", action="store_true", help="只输出盘盈、盘亏、未盘或账面无记录；汇总仍统计全部")
    for name in ("book", "count"):
        parser.add_argument("--" + name + "-encoding", choices=("utf-8-sig", "gb18030"), default="utf-8-sig")
    args = parser.parse_args(argv)
    try:
        book = read_rows(args.book, "book", args.book_encoding)
        count = read_rows(args.count, "count", args.count_encoding)
        if not book and not count:
            raise ValueError("两份文件都没有数据行")
        rows = list(reconcile(book, count))
        report_rows = [row for row in rows if row[-1] != "一致"] if args.exceptions_only else rows
        # Validate and serialize completely before creating the output.
        out = io.StringIO(newline="")
        writer = csv.writer(out)
        writer.writerow(FIELDS)
        for wh, sku, expected, observed, delta, status in report_rows:
            writer.writerow((spreadsheet_text(wh), spreadsheet_text(sku), expected, observed, delta, status))
        with args.output.open("x", encoding="utf-8-sig", newline="") as target:
            target.write(out.getvalue())
    except (OSError, ValueError) as exc:
        print(f"未能生成报告：{exc}", file=sys.stderr)
        return 2
    summary = Counter(row[-1] for row in rows)
    coverage = f"共 {len(rows)} 行"
    if args.exceptions_only:
        coverage = f"核对 {len(rows)} 行，输出 {len(report_rows)} 条待核对记录"
    print(f"已生成 {args.output}：{coverage}；" + "、".join(f"{k} {v}" for k, v in sorted(summary.items())))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
