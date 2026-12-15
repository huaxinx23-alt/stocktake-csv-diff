#!/usr/bin/env python3
"""Optional desktop front end for stockdiff; all files stay on the device."""
import hashlib
import sys
from collections import Counter
from pathlib import Path
from queue import Empty, Queue
from threading import Thread

from stockdiff import FIELDS, read_rows, reconcile, warehouse_notices, write_report

PREVIEW_LIMIT = 500
ENCODINGS = ("utf-8-sig", "gb18030")


class PreviewOutOfDate(ValueError):
    """An input changed or could not be checked."""


def _preview_result(book, count):
    if not book and not count:
        raise ValueError("两份文件都没有数据行")
    rows = tuple(reconcile(book, count))
    return rows, tuple(warehouse_notices(book, count))


def build_preview(book_path, count_path, book_encoding, count_encoding):
    return _preview_result(read_rows(book_path, "book", book_encoding),
                           read_rows(count_path, "count", count_encoding))


def capture_preview(book_path, count_path, book_encoding, count_encoding):
    inputs = ((book_path, "book", book_encoding),
              (count_path, "count", count_encoding))
    parsed, sources = [], []
    for path, role, encoding in inputs:
        path = path.absolute()
        data = path.read_bytes()
        parsed.append(read_rows(path, role, encoding, snapshot=data))
        sources.append((path, hashlib.sha256(data).digest()))
        del data
    rows, notes = _preview_result(*parsed)
    return rows, notes, tuple(sources)


def export_preview(target, rows, sources):
    for label, (path, expected) in zip(("账面表", "实盘表"), sources):
        digest = hashlib.sha256()
        try:
            with path.open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
        except OSError as exc:
            raise PreviewOutOfDate(f"{label}无法读取，请重新核对预览。") from exc
        if digest.digest() != expected:
            raise PreviewOutOfDate(f"{label}已更改，请重新核对预览。")
    write_report(target, rows)


def visible_rows(rows, exceptions_only):
    return tuple(r for r in rows if r[-1] != "一致") if exceptions_only else rows


def build_window(root):
    import tkinter as tk
    from tkinter import filedialog, ttk

    root.title("库存盘点对账")
    root.minsize(620, 450)
    root.geometry("840x610")
    body = ttk.Frame(root, padding=16)
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)
    body.rowconfigure(6, weight=1)

    ttk.Label(body, text="库存盘点对账", font=("TkDefaultFont", 17, "bold")).grid(
        row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
    ttk.Label(body, text="选两份 CSV → 预览差异 → 导出 Excel 或 CSV。文件不会上传。").grid(
        row=1, column=0, columnspan=4, sticky="w", pady=(0, 16))

    paths = [tk.StringVar(root), tk.StringVar(root)]
    enc = [tk.StringVar(root, ENCODINGS[0]), tk.StringVar(root, ENCODINGS[0])]
    exceptions = tk.BooleanVar(root, True)
    status = tk.StringVar(root, "请选择账面表和实盘表。")
    warnings = tk.StringVar(root, "")
    rows = ()
    preview_key = None
    sources = ()
    busy = False
    pending = Queue()

    def choose_file(var, title):
        result = filedialog.askopenfilename(parent=root, title=title,
                                            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")])
        if result:
            var.set(result)

    for i, label in enumerate(("账面 CSV", "实盘 CSV")):
        ttk.Label(body, text=label).grid(row=i+2, column=0, sticky="w", pady=5, padx=(0, 10))
        ttk.Entry(body, textvariable=paths[i]).grid(row=i+2, column=1, sticky="ew")
        ttk.Button(body, text="选择…", command=lambda i=i, label=label: choose_file(paths[i], label)).grid(
            row=i+2, column=2, padx=8)
        ttk.Combobox(body, textvariable=enc[i], values=ENCODINGS, state="readonly", width=12).grid(
            row=i+2, column=3, sticky="e")

    bar = ttk.Frame(body)
    bar.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(14, 8))
    ttk.Label(body, textvariable=status, wraplength=770).grid(
        row=5, column=0, columnspan=4, sticky="w", pady=(0, 6))

    panel = ttk.Frame(body)
    panel.grid(row=6, column=0, columnspan=4, sticky="nsew")
    panel.columnconfigure(0, weight=1)
    panel.rowconfigure(0, weight=1)
    column_ids = ("warehouse", "sku", "book", "count", "delta", "status")
    grid = ttk.Treeview(panel, columns=column_ids, show="headings", height=10)
    for i, (column, heading) in enumerate(zip(column_ids, FIELDS)):
        grid.heading(column, text=heading)
        grid.column(column, width=(120, 165, 75, 75, 75, 155)[i], minwidth=55,
                    anchor="e" if 2 <= i <= 4 else "w")
    grid.grid(row=0, column=0, sticky="nsew")
    scroll = ttk.Scrollbar(panel, orient="vertical", command=grid.yview)
    scroll.grid(row=0, column=1, sticky="ns")
    grid.configure(yscrollcommand=scroll.set)
    ttk.Label(body, textvariable=warnings, wraplength=770).grid(
        row=7, column=0, columnspan=4, sticky="w", pady=(8, 0))

    def key():
        return tuple(v.get() for v in (*paths, *enc))

    def clear_grid():
        children = grid.get_children()
        if children:
            grid.delete(*children)

    def show():
        clear_grid()
        selection = visible_rows(rows, exceptions.get())
        for row in selection[:PREVIEW_LIMIT]:
            grid.insert("", "end", values=tuple("" if v is None else v for v in row))
        totals = "、".join(f"{k} {v}" for k,v in sorted(Counter(r[-1] for r in rows).items()))
        status.set(f"核对 {len(rows)} 行；{totals}。准备导出 {len(selection)} 行"
                   + (f"（屏幕只预览前 {PREVIEW_LIMIT} 行）。" if len(selection) > PREVIEW_LIMIT else "。"))

    def invalidate(*_):
        nonlocal rows, preview_key, sources
        rows = ()
        sources = ()
        preview_key = None
        clear_grid()
        warnings.set("")
        export_button.configure(state="disabled")
        if not busy:
            status.set("输入已更改，请点击「核对预览」。")

    def work(fn, after):
        nonlocal busy
        busy = True
        filter_button.state(["disabled"])
        preview_button.configure(state="disabled")
        export_button.configure(state="disabled")
        def run():
            try:
                pending.put((fn(), None))
            except Exception as exc:
                pending.put((None, exc))
        def poll():
            nonlocal busy
            try:
                result, error = pending.get_nowait()
            except Empty:
                root.after(50, poll)
                return
            busy = False
            filter_button.state(["!disabled"])
            preview_button.configure(state="normal")
            if error:
                if isinstance(error, PreviewOutOfDate):
                    invalidate()
                status.set(f"未完成：{error}")
                if preview_key is not None and preview_key == key():
                    export_button.configure(state="normal")
            else:
                after(result)
        Thread(target=run, daemon=True).start()
        root.after(50, poll)

    def preview():
        nonlocal rows, preview_key
        if not all(v.get().strip() for v in paths):
            status.set("请先选好两份 CSV。")
            return
        invalidate()
        snapshot = key()
        status.set("正在核对…")
        def done(result):
            nonlocal rows, preview_key, sources
            if snapshot != key():
                status.set("输入在核对期间更改，请重新预览。")
                return
            rows, notices, sources = result
            preview_key = snapshot
            if notices:
                warnings.set("\n".join(notices))
            show()
            export_button.configure(state="normal")
        work(lambda: capture_preview(Path(snapshot[0]), Path(snapshot[1]), *snapshot[2:]), done)

    def export():
        if preview_key is None or preview_key != key():
            status.set("请先核对预览。")
            return
        target = filedialog.asksaveasfilename(parent=root, title="导出刚才预览的结果",
                    initialfile="盘点对账.xlsx", defaultextension=".xlsx",
                    confirmoverwrite=False, filetypes=[("Excel 报告", "*.xlsx"), ("CSV 报告", "*.csv")])
        if not target:
            return
        path = Path(target)
        if path.suffix.lower() not in (".csv", ".xlsx"):
            status.set("报告文件名须以 .xlsx 或 .csv 结尾。")
            return
        selection = visible_rows(rows, exceptions.get())
        status.set("正在导出…")
        def done(_):
            status.set(f"已保存 {len(selection)} 行：{path}")
            if preview_key is not None and preview_key == key():
                export_button.configure(state="normal")
        checked_sources = sources
        work(lambda: export_preview(path, selection, checked_sources), done)

    def close():
        if busy:
            status.set("操作正在执行，请稍候再关闭。")
        else:
            root.destroy()

    preview_button = ttk.Button(bar, text="核对预览", command=preview)
    preview_button.pack(side="left")
    filter_button = ttk.Checkbutton(bar, text="只看待核对", variable=exceptions,
                                    command=lambda: show() if preview_key is not None and not busy else None)
    filter_button.pack(side="left", padx=12)
    export_button = ttk.Button(bar, text="导出报告…", command=export, state="disabled")
    export_button.pack(side="right")
    for v in (*paths, *enc):
        v.trace_add("write", invalidate)
    root.protocol("WM_DELETE_WINDOW", close)
    # Return widget controls for an isolated integration smoke test.
    return paths, preview_button, export_button, filter_button, grid, status


def main():
    try:
        import tkinter as tk
    except ImportError:
        print("桌面界面需要带有 Tkinter 的 Python；也可以继续使用 stockdiff.py 命令行。", file=sys.stderr)
        return 2
    try:
        root = tk.Tk()
    except tk.TclError:
        print("未能打开桌面窗口。请在有桌面的设备上运行，或使用命令行版本。", file=sys.stderr)
        return 2
    build_window(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
