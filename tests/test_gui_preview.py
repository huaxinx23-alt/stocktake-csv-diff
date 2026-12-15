import csv
import os
import tempfile
import time
from threading import Event
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from stockdiff_gui import build_preview, build_window, visible_rows, write_report

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class PreviewLogicTests(unittest.TestCase):
    def test_model_and_both_exports(self):
        book = EXAMPLES / "book.csv"
        count = EXAMPLES / "count.csv"
        before = book.read_bytes(), count.read_bytes()
        rows, notes = build_preview(book, count, "utf-8-sig", "utf-8-sig")
        self.assertEqual(len(rows), 7)
        self.assertFalse(notes)
        subset = visible_rows(rows, True)
        self.assertEqual(len(subset), 6)
        self.assertFalse(any(r[-1] == "一致" for r in subset))
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "report.csv"
            write_report(p, subset)
            with p.open(encoding="utf-8-sig", newline="") as f:
                exported = list(csv.DictReader(f))
            self.assertEqual(len(exported), 6)
            self.assertIn("00017", {r["SKU"] for r in exported})
            q = Path(t) / "report.xlsx"
            write_report(q, rows)
            with ZipFile(q) as z:
                self.assertIsNone(z.testzip())
            with self.assertRaises(FileExistsError):
                write_report(p, rows)
        self.assertEqual(before, (book.read_bytes(), count.read_bytes()))

    def test_invalid_file_does_not_return_a_preview(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "bad.csv"
            p.write_text("仓库,SKU,账面数\nA,01,2.5\n", encoding="utf-8-sig")
            with self.assertRaisesRegex(ValueError, "整件数"):
                build_preview(p, EXAMPLES / "count.csv", "utf-8-sig", "utf-8-sig")


class VisibleWidgetSmokeTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" or os.environ.get("DISPLAY"), "requires a desktop display")
    def test_preview_export_and_invalidation(self):
        try:
            import tkinter as tk
        except ImportError:
            self.skipTest("Tkinter unavailable")
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        paths, preview, export, filter_button, grid, status = build_window(root)
        self.assertTrue(export.instate(["disabled"]))
        paths[0].set(str(EXAMPLES / "book.csv"))
        paths[1].set(str(EXAMPLES / "count.csv"))
        preview.invoke()

        def wait_until(predicate):
            until = time.monotonic() + 4
            while not predicate() and time.monotonic() < until:
                root.update()
                time.sleep(.01)
            self.assertTrue(predicate(), status.get())

        wait_until(lambda: not export.instate(["disabled"]))
        self.assertEqual(len(grid.get_children()), 6)
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "review.csv"
            started, unpause = Event(), Event()
            def gated_save(target, selection):
                started.set()
                if not unpause.wait(4):
                    raise RuntimeError("gated save timed out")
                write_report(target, selection)
            with patch("tkinter.filedialog.asksaveasfilename", return_value=str(path)), \
                 patch("stockdiff_gui.write_report", side_effect=gated_save):
                export.invoke()
                try:
                    self.assertTrue(started.wait(4))
                    self.assertTrue(filter_button.instate(["disabled"]))
                    filter_button.invoke()
                    self.assertTrue(filter_button.instate(["selected"]))
                    self.assertEqual(len(grid.get_children()), 6)
                finally:
                    unpause.set()
                wait_until(lambda: status.get().startswith("已保存"))
            self.assertFalse(filter_button.instate(["disabled"]))
            with path.open(encoding="utf-8-sig", newline="") as f:
                self.assertEqual(len(list(csv.DictReader(f))), 6)
            filter_button.invoke()
            self.assertEqual(len(grid.get_children()), 7)
            second = Path(t) / "all.csv"
            with patch("tkinter.filedialog.asksaveasfilename", return_value=str(second)):
                export.invoke()
                wait_until(lambda: status.get().startswith("已保存"))
            with second.open(encoding="utf-8-sig", newline="") as f:
                self.assertEqual(len(list(csv.DictReader(f))), 7)
            original = second.read_bytes()
            with patch("tkinter.filedialog.asksaveasfilename", return_value=str(second)):
                export.invoke()
                wait_until(lambda: status.get().startswith("未完成"))
            self.assertFalse(filter_button.instate(["disabled"]))
            self.assertFalse(export.instate(["disabled"]))
            self.assertEqual(second.read_bytes(), original)
        paths[1].set("changed.csv")
        self.assertTrue(export.instate(["disabled"]))
        self.assertEqual(len(grid.get_children()), 0)
