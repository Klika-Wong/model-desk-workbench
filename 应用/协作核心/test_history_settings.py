"""Exercise history preferences through their Qt controls with an isolated service."""
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "桌面程序"))
from history_settings import HistorySettings


class HistorySettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.project = Path.cwd()
        self.calls = []
        self.page = HistorySettings(self, self.project)
        self.page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.page.resize(425, 385)
        self.page.show()
        self.addCleanup(self.page.close)
        self.wait()

    def wait(self):
        deadline = time.monotonic() + 3
        while self.page.busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.002)
        self.app.processEvents()
        self.assertFalse(self.page.busy)

    def test_native_panel_confirms_each_read_and_clears_on_scope_change(self):
        from PySide6.QtWidgets import QMessageBox
        self.active_project = self.project.resolve()
        panel = self.page.native_panel
        self.page.native_toggle.click()
        panel.session.setText("fixture")
        panel.action.setCurrentIndex(panel.action.findData("read"))
        result = dict(api="ok", turns=[dict(index=0, question="Question", answer="Fixture answer")])
        with patch.object(self, "desktop_native", return_value=result, create=True) as invoke:
            with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Cancel):
                panel.run.click()
                invoke.assert_not_called()
            with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Yes):
                panel.run.click()
            deadline = time.monotonic() + 4
            while not panel.isEnabled() and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.005)
            self.assertIn("Fixture answer", panel.result.toPlainText())
            invoke.assert_called_once()
            panel.source.setCurrentIndex(1)
            self.assertEqual(panel.result.toPlainText(), "")
            self.assertEqual(panel.action.findData("sync"), -1)

    def dispatch(self, method, path, query, data):
        payload = query if method == "GET" else data
        self.calls.append((method, path, payload))
        assert Path(payload["project"]) == self.project
        if path == "history/retention":
            return dict(project=str(self.project), policy=dict(mode=payload.get("mode", "manual"),
                        days=payload.get("days", 90), next_at=None), last_cleanup=None)
        if path == "history/preview":
            return dict(project=str(self.project), days=payload["days"], cutoff="2026-01-10", token="sample",
                        eligible=2, total_bytes=300, groups=[dict(id="dialogues", count=2, bytes=300)])
        if path == "history/cleanup":
            assert data["token"] == "sample"
            return dict(at="2026-12-09", removed=2)
        if path == "history/tasks":
            return dict(project=str(self.project), items=[dict(task="example", host="codex", turns=3, bytes=64,
                cache_read_tokens=None, cache_write_tokens=0, updated_at="2026-12-09")])
        raise AssertionError(path)

    def test_modes_and_confirmation(self):
        p = self.page
        self.assertFalse(p.clean.isEnabled())
        p.inspect.click()
        self.wait()
        self.assertTrue(p.clean.isEnabled())
        p.mode.setCurrentIndex(p.mode.findData("custom"))
        p.days.setValue(120)
        self.assertIsNone(p.preview)
        self.assertFalse(p.clean.isEnabled())
        p.save.click()
        self.wait()
        self.assertEqual(self.calls[-1][2]["days"], 120)
        p.mode.setCurrentIndex(p.mode.findData("quarterly"))
        self.assertEqual(p.days.value(), 90)
        self.assertFalse(p.days.isEnabled())
        p.inspect.click()
        self.wait()
        with patch.object(QMessageBox, "exec", return_value=0):
            p.clean.click()
        self.assertEqual(self.calls[-1][1], "history/preview")
        with patch.object(QMessageBox, "exec", lambda box: box.buttons()[next(
                i for i,b in enumerate(box.buttons()) if box.buttonRole(b)==QMessageBox.ButtonRole.DestructiveRole)].click()):
            p.clean.click()
        self.wait()
        self.assertEqual(self.calls[-1], ("POST", "history/cleanup", dict(project=str(self.project), days=90, token="sample")))
        self.assertFalse(p.clean.isEnabled())

    def test_custom_days_and_never_controls(self):
        p = self.page
        self.assertFalse(p.days.isVisible())
        p.mode.setCurrentIndex(p.mode.findData("custom"))
        self.assertTrue(p.days.isVisible())
        p.days.setValue(89)
        p.save.click()
        self.wait()
        self.assertEqual(self.calls[-1][2]["days"], 89)
        p.mode.setCurrentIndex(p.mode.findData("never"))
        p.save.click()
        self.wait()
        self.assertFalse(p.days.isVisible())
        self.assertFalse(p.inspect.isVisible())
        self.assertFalse(p.clean.isVisible())
        self.assertTrue(p.history_button.isEnabled())
        p.set_language("en")
        self.assertEqual(p.mode.currentText(), "Never clean up")

    def test_cache_usage_and_language(self):
        p = self.page
        self.assertFalse(any(row[1] == "history/tasks" for row in self.calls))
        p.history_button.click()
        self.wait()
        self.assertIn("— / 0", p.history_list.item(0).text())
        for lang, title in (("en", "Custom interval"), ("zh-CN", "自定义清理间隔")):
            p.set_language(lang)
            self.app.processEvents()
            self.assertEqual(p.mode.itemText(2), title)
            self.assertEqual(p.horizontalScrollBar().maximum(), 0)
        self.assertEqual(len(self.calls), 2)
