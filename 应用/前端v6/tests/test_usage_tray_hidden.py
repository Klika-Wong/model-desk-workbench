"""Offscreen tray checks. No server, desktop process, network, or real notifications."""
import os
import sys
import unittest
from datetime import timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QWidget

here = Path(__file__).resolve().parent
desktop = here if (here / "usage_tray.py").is_file() else here.parents[1] / "桌面程序"
with patch.object(sys, "path", [str(desktop), *sys.path]), patch.dict(sys.modules, {
    "v6_store": SimpleNamespace(ZONE=timezone.utc),
    "interface_language": SimpleNamespace(english=lambda: {}, translate_widgets=lambda *_: None),
}):
    from usage_tray import UsageTray


def sample():
    return dict(day="2026-12-01", calls=7, errors=[], complete=7, input=10, output=12,
                input_known=True, output_known=True, companies=[dict(models=[dict(model="A", calls=7)])])


class HiddenTrayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = QWidget()
        self.addCleanup(self.host.close)
        self.feed = Mock()
        self.rows = [dict(turn="job", project="demo", workdir="demo", session="s", host="fixture",
                          task_title="Task", steps=[dict(label="step", status="running")], waiting=0)]
        self.requests = [dict(project="demo", session="s", workdir="demo", turn="job",
                              receipt="r", title="file", detail="details", options=[])]
        self.feed.side_effect = lambda *, tray, details=False: dict(
            activity=self.rows, items=self.requests if details and self.rows and self.rows[0]["waiting"] else [])
        with patch.object(UsageTray, "refresh"):
            self.tray = UsageTray(self.host, SimpleNamespace(activity_feed=self.feed))
        self.tray.refresh = Mock()
        self.tray.notify = Mock()
        self.addCleanup(self.tray.stop)

    def test_hidden_ticks_and_background_notifications(self):
        tray = self.tray
        with patch.object(tray, "paint_activity", wraps=tray.paint_activity) as paint, \
                patch.object(tray, "render_steps", wraps=tray.render_steps) as steps:
            tray.backgrounded()
            self.assertIn("后台", tray.notify.call_args.args[0])
            self.assertTrue(tray.activity_action.isVisible())
            self.assertEqual(tray.last_badge[0], "▶1")
            self.rows[0]["waiting"] = 1
            for _ in range(8):
                tray.activity_timer.timeout.emit()
            tray.render(sample())
            tray.set_language("zh-CN")
            self.assertEqual(tray.last_badge[0], "!")
            self.assertIn("待授权", tray.icon.toolTip())
            self.assertIn("待授权", tray.notify.call_args.args[0])
            self.assertEqual(tray.notify.call_count, 2)
            self.assertEqual(tray.task_list.count(), 0)
            self.assertNotIn("steps", tray.active_rows[0])
            self.assertNotIn("companies", tray.last_sample)
            self.assertFalse(tray.pending or tray.current_activity or tray.all_requests)
            self.rows.clear()
            tray.refresh_activity()
            self.assertFalse(tray.activity_action.isVisible())
            self.assertEqual(tray.last_badge[0], "7")
            self.assertEqual(tray.notify.call_count, 3)
            self.assertIn("没有运行", tray.notify.call_args.args[0])
            paint.assert_not_called()
            steps.assert_not_called()
            self.assertTrue(all(c.kwargs == dict(tray=True) for c in self.feed.call_args_list))

    def test_open_hide_busy_reopen_and_restore(self):
        tray = self.tray
        self.rows[0]["waiting"] = 1
        tray.open_panel()
        self.feed.assert_called_with(tray=True, details=True)
        self.assertTrue(tray.permission_box.isVisible())
        self.assertIn("details", tray.request_body.toPlainText())
        tray.step_button.click()
        self.assertIn("step", tray.step_view.toPlainText())
        tray.render(sample())
        self.assertTrue(tray.rank.isVisible())
        tray.hide()
        self.assertFalse(tray.pending or tray.all_requests or tray.current_activity)
        self.assertFalse(tray.request_body.toPlainText() or tray.step_view.toPlainText())
        self.assertNotIn("steps", tray.active_rows[0])
        self.assertNotIn("companies", tray.last_sample)
        self.assertEqual(tray.timer.interval(), 300000)
        tray.finish_decision("done", True)
        self.feed.assert_called_with(tray=True)
        self.assertFalse(tray.pending or tray.all_requests or tray.current_activity)
        self.feed.side_effect = None
        self.feed.return_value = None
        tray.open_panel()
        tray.set_language("zh-CN")
        self.assertFalse(tray.permission_box.isVisible() or tray.task_summary.isVisible())
        self.assertEqual(tray.last_badge[0], "!")
        self.feed.return_value = dict(activity=self.rows, items=self.requests)
        tray.refresh_activity()
        self.assertTrue(tray.permission_box.isVisible())
        tray.restore()
        tray.host_visibility(True)
        self.assertTrue(self.host.isVisible() and tray.activity_timer.isActive())
        self.assertEqual(tray.timer.interval(), 60000)
        self.assertFalse(tray.pending or tray.current_activity)
        tray.notify.reset_mock()
        self.feed.return_value = dict(activity=[], items=[])
        tray.refresh_activity()
        tray.notify.assert_not_called()

    def test_transition_to_idle_lease_and_shutdown(self):
        tray = self.tray
        tray.refresh_activity()
        self.rows[0].update(status="idle_read_lease", read_granted=True, read_remaining_seconds=60)
        tray.refresh_activity()
        self.assertFalse(tray.activity_action.isVisible())
        self.assertIsNone(tray.last_badge)
        tray.notify.assert_called_once()
        tray.open_panel()
        self.assertTrue(tray.revoke.isVisible())
        self.assertTrue(tray.step_button.isHidden())
        tray.stop()
        self.feed.reset_mock()
        tray.refresh_activity()
        tray.open_panel()
        self.feed.assert_not_called()
        self.assertFalse(tray.timer.isActive() or tray.activity_timer.isActive())


if __name__ == "__main__":
    unittest.main()
