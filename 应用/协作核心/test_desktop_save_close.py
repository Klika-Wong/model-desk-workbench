import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "桌面程序"))
import v6_window


def window():
    host = Mock()
    host._closing = False
    host._saving_page = False
    host._standby.asleep = False
    host._page_saved_for_close = False
    host.server.thread.is_alive.return_value = False
    return host


class SaveCloseTest(unittest.TestCase):
    def test_close_with_work_backgrounds_without_quitting(self):
        host = window()
        host.server.app.state.service.has_running.return_value = True
        event = Mock()
        with patch.object(v6_window.QMessageBox, "question") as question:
            v6_window.WorkbenchV6Window.closeEvent(host, event)
        question.assert_not_called()
        event.ignore.assert_called_once()
        host._background.assert_called_once()
        host.server.request_stop.assert_not_called()

    def test_work_arriving_during_save_prevents_idle_exit(self):
        host = window()
        host.server.app.state.service.prepare_exit.return_value = False
        v6_window.WorkbenchV6Window._close_saved_page(host)
        host._background.assert_called_once()
        host.close.assert_not_called()
        self.assertFalse(host._page_saved_for_close)

    def test_no_tray_minimizes_instead_of_hiding(self):
        host = window()
        host.usage_tray.icon.isSystemTrayAvailable.return_value = False
        v6_window.WorkbenchV6Window._background(host)
        host.showMinimized.assert_called_once()
        host.hide.assert_not_called()

    def test_explicit_exit_requires_one_confirmation(self):
        host = window()
        host.server.app.state.service.has_running.return_value = True
        host._begin_close.side_effect = lambda: setattr(host, "_closing", True)
        host._close_saved_page.side_effect = lambda **kw: v6_window.WorkbenchV6Window._close_saved_page(host, **kw)
        host.close.side_effect = lambda: v6_window.WorkbenchV6Window.closeEvent(host, Mock())
        host._save_page.side_effect = lambda continuation: continuation()
        with patch.object(v6_window.QMessageBox, "question", return_value=v6_window.QMessageBox.StandardButton.Yes) as question:
            v6_window.WorkbenchV6Window.request_exit(host)
        host.server.app.state.service.prepare_exit.assert_called_once_with(confirmed=True)
        self.assertEqual(question.call_count, 1)
        host.server.stop.assert_called_once()

    def test_missing_reply_from_loaded_page_keeps_window(self):
        host = window()
        host._usage_page_ready = True
        continuation = Mock()
        replies = []
        host.page.runJavaScript.side_effect = lambda script, callback: replies.append(callback)
        with patch.object(v6_window.QTimer, "singleShot"), patch.object(v6_window.QMessageBox, "warning") as warning:
            v6_window.WorkbenchV6Window._save_page(host, continuation)
            replies[0](None)
            replies[1](None)
        continuation.assert_not_called()
        warning.assert_called_once()

    def test_repeated_close_during_save_does_not_prompt(self):
        host = window()
        host._saving_page = True
        with patch.object(v6_window.QMessageBox, "question") as question:
            v6_window.WorkbenchV6Window.closeEvent(host, Mock())
        question.assert_not_called()

    def test_renderer_without_callback_has_watchdog(self):
        host = window()
        continuation = Mock()
        timers = []
        with patch.object(v6_window.QTimer, "singleShot", side_effect=lambda delay, callback: timers.append((delay, callback))), patch.object(v6_window.QMessageBox, "warning"):
            v6_window.WorkbenchV6Window._save_page(host, continuation)
            watchdogs = [callback for delay, callback in timers if delay == 15000]
            self.assertEqual(len(watchdogs), 1)
            watchdogs[0]()
        self.assertFalse(host._saving_page)
        host.view.setEnabled.assert_called_with(True)
        continuation.assert_not_called()

    def test_late_reply_after_timeout_cannot_close(self):
        host = window()
        continuation = Mock()
        replies = []
        host.page.runJavaScript.side_effect = lambda script, callback: replies.append(callback)
        with patch.object(v6_window.QTimer, "singleShot"), patch.object(v6_window.QMessageBox, "warning"), patch.object(v6_window, "monotonic", side_effect=[0, 16]):
            v6_window.WorkbenchV6Window._save_page(host, continuation)
            replies[0](None)
            replies[1]("pending")
            replies[1]("saved")
        continuation.assert_not_called()
        self.assertFalse(host._saving_page)


if __name__ == "__main__":
    unittest.main()
