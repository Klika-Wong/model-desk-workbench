"""Regression for the first-use dialog with long paths and WorkBuddy offline."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QWidget

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP / "桌面程序"))
from first_use_settings import FirstUseDialog
from first_use_widgets import ElidedLabel


class FirstUseLayoutTests(unittest.TestCase):
    def test_long_path_and_workbuddy_notice_fit_after_resize_and_refresh(self):
        app = QApplication.instance() or QApplication([])
        owner = QWidget()
        self.addCleanup(owner.close)
        with patch.object(FirstUseDialog, "scan"):
            dialog = FirstUseDialog(owner, SimpleNamespace(project=Path.cwd()))
        self.addCleanup(dialog.close)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        path = "C:/工具/" + "long folder/" * 16 + "codex.cmd"
        report = dict(programs={"WorkBuddy": "workbuddy.exe", "Codex": path},
                      custom={}, sources=[], reads={})
        dialog.display(report)
        dialog.display(report)
        self.assertEqual(dialog.program_list.count(), 2)
        row = dialog.workbuddy_row
        row.open_button.show()
        row.message("WorkBuddy 主窗口未打开。请进入新任务界面后再切换型号。" * 3)
        dialog.show()
        for width, height in ((780, 580), (640, 520)):
            with self.subTest(width=width):
                dialog.resize(width, height)
                for _ in range(8):
                    app.processEvents()
                viewport = dialog.programs.viewport()
                self.assertEqual(dialog.programs.horizontalScrollBar().maximum(), 0)
                for widget in (row.button, row.open_button, row.model, row.notice):
                    bounds = widget.rect().translated(widget.mapTo(viewport, QPoint(0, 0)))
                    self.assertTrue(viewport.rect().contains(bounds), widget.text())
                self.assertGreaterEqual(row.notice.height(), row.notice.heightForWidth(row.notice.width()))
                self.assertGreater(row.notice.geometry().top(), row.model.geometry().bottom())
                label = next(w for w in dialog.findChildren(ElidedLabel) if w.toolTip() == path)
                self.assertIn("…", label.text())
                self.assertTrue(label.text().endswith("codex.cmd"))
                with patch.object(QApplication, "clipboard") as clipboard:
                    label.actions()[0].trigger()
                    clipboard.return_value.setText.assert_called_once_with(path)
