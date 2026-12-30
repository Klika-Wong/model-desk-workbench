"""Exercise production desktop readiness handlers without starting a WebEngine renderer."""
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "桌面程序"))
from v6_window import WorkbenchV6Window


class DesktopReadiness(unittest.TestCase):
    def setUp(self):
        self.callbacks = []
        self.timers = []
        self.times = [0.]
        self.host = SimpleNamespace(
            server=Mock(), _activity_pending=False,
            _standby=SimpleNamespace(restore_drafts=lambda generation, done: done(True)),
            _closing=False, _usage_page_ready=False, _usage_pending=False, _readiness_generation=0,
            _recovery_button=object(), statusBar=Mock(), page=SimpleNamespace(renderProcessPid=lambda: 123, runJavaScript=Mock(side_effect=self.js)),
            connection_settings=SimpleNamespace(error_count=1), _publish_errors=Mock(),
            _show_view_problem=Mock(), _last_renderer_restart=float("-inf"), _reload_view=Mock())
        for name in ("_usage_loading", "_usage_loaded", "_page_available", "_renderer_stopped",
                     "_invalidate_readiness", "_readiness_problem"):
            setattr(self.host, name, getattr(WorkbenchV6Window, name).__get__(self.host))
        timer=patch("v6_window.QTimer", SimpleNamespace(singleShot=self.timer))
        clock=patch("v6_window.monotonic", side_effect=lambda: self.times[0])
        self.addCleanup(timer.stop)
        self.addCleanup(clock.stop)
        timer.start()
        clock.start()

    def timer(self, milliseconds, callback):
        self.timers.append((milliseconds, callback))

    def js(self, expression, callback):
        self.assertIn(".workspace-shell", expression)
        self.callbacks.append(callback)

    def test_load_finished_does_not_make_unmounted_shell_available(self):
        self.host._usage_loaded(True)
        self.assertFalse(self.host._usage_page_ready)
        self.assertEqual(len(self.callbacks),1)
        self.callbacks.pop(0)(False)
        self.assertFalse(self.host._usage_page_ready)
        self.timers.pop(0)[1]()
        self.callbacks.pop(0)(True)
        self.assertTrue(self.host._usage_page_ready)
        self.host.statusBar().hide.assert_called_once()
        self.host._publish_errors.assert_called_once_with(1)

    def test_no_callback_shows_recovery_and_ignores_late_result(self):
        self.host._usage_loaded(True)
        self.assertEqual(len(self.callbacks),1)
        pending=self.callbacks.pop(0)
        self.times[0]=6.
        self.timers.pop(0)[1]()
        self.assertFalse(self.host._usage_page_ready)
        self.host._show_view_problem.assert_called_once()
        pending(True)
        self.assertFalse(self.host._usage_page_ready)

    def test_navigation_replaces_previous_probe_and_native_rejection_can_stay_ready(self):
        self.host._usage_loaded(True)
        self.assertEqual(len(self.callbacks),1)
        old=self.callbacks.pop(0)
        self.host._usage_loading()
        self.host._usage_loaded(False)
        old(True)
        self.assertFalse(self.host._usage_page_ready)
        self.callbacks.pop(0)(True)
        self.assertTrue(self.host._usage_page_ready)
        self.host._show_view_problem.assert_not_called()

    def test_hung_navigation_has_a_deadline_without_load_finished(self):
        self.host._usage_loading()
        self.assertEqual(len(self.timers),1, "loadStarted must arm a navigation timeout")
        self.times[0]=6.
        self.timers.pop(0)[1]()
        self.host._show_view_problem.assert_called_once()
        self.assertFalse(self.host._usage_page_ready)
        self.host._usage_loaded(True)
        self.callbacks.pop(0)(True)
        self.assertTrue(self.host._usage_page_ready)

    def test_loading_watchdog_does_not_override_a_later_mount_probe(self):
        self.host._usage_loading()
        self.assertEqual(len(self.timers),1, "loadStarted must arm a navigation timeout")
        nav_deadline=self.timers.pop(0)[1]
        self.times[0]=2.
        self.host._usage_loaded(True)
        nav_deadline()
        self.host._show_view_problem.assert_not_called()
        self.callbacks.pop(0)(True)
        self.assertTrue(self.host._usage_page_ready)

    def test_renderer_exit_cancels_probe_and_auto_reload_is_rate_limited(self):
        self.host._usage_loaded(True)
        self.assertEqual(len(self.callbacks),1)
        result=self.callbacks.pop(0)
        status=SimpleNamespace(name="AbnormalTerminationStatus")
        self.host._renderer_stopped(status,49)
        result(True)
        self.assertFalse(self.host._usage_page_ready)
        self.host._renderer_stopped(status,49)
        reloads=[callback for delay,callback in self.timers if delay==100]
        self.assertEqual(len(reloads),1)
        reloads[0]()
        self.host._reload_view.assert_called_once()

    def test_timeout_label_is_english_for_english_native_shell(self):
        host=SimpleNamespace(
            reading_size=SimpleNamespace(language="en"), _recovery_button=Mock(),
            statusBar=Mock(), connection_settings=SimpleNamespace(record_error=Mock()))
        WorkbenchV6Window._show_view_problem(host, "工作台页面未就绪，请重新载入", "timeout",
                                           english_message="The Workbench page is not ready. Reload the interface.")
        host.statusBar().showMessage.assert_called_once_with("The Workbench page is not ready. Reload the interface.")
        host.connection_settings.record_error.assert_called_once_with(
            "The Workbench page is not ready. Reload the interface.", "timeout")


if __name__ == "__main__":
    unittest.main()
