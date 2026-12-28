"""Exercise background and first-use transitions without a running Qt application."""
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import connection_settings as diagnostics
import usage_tray
from v6_window import WorkbenchV6Window


class DeferredDesktopTests(TestCase):
    def test_settings_imports_when_requested_and_preserves_owner(self):
        window = object()
        open_settings = Mock()
        with patch.dict(sys.modules, first_use_settings=SimpleNamespace(open_settings=open_settings)):
            WorkbenchV6Window._open_settings(window)
        open_settings.assert_called_once_with(window)

    def test_unread_count_before_dialog_and_first_open_history(self):
        state = Mock(_controls_ready=False, error_count=0, acknowledged=set(),
                     codex_errors=[(1, "one", "detail")], local_errors=[(2, "two", "new")],
                     exe=None, opened_at=None, language="zh-CN")
        state.toggle.isChecked.return_value = True
        state.render_errors = lambda: diagnostics.ConnectionSettings.render_errors(state)
        state.render_errors()
        state.error_view.setPlainText.assert_not_called()
        state.errors_changed.emit.assert_called_once_with(2)
        for name in ("QLabel", "QPushButton", "QHBoxLayout", "QPlainTextEdit"):
            self.enterContext(patch.object(diagnostics, name))
        diagnostics.ConnectionSettings._ensure_controls(state)
        diagnostics.ConnectionSettings._ensure_controls(state)
        diagnostics.QPlainTextEdit.assert_called_once()
        content = state.error_view.setPlainText.call_args.args[0]
        self.assertLess(content.index("new"), content.index("detail"))
        diagnostics.ConnectionSettings.mark_errors_read(state)
        self.assertEqual(state.error_count, 0)
        state.errors_changed.emit.assert_called_with(0)
        state.preferences.setValue.assert_called_once_with("diagnostics/read", sorted(state.displayed_ids))

    def test_hidden_notification_keeps_summary_until_explicit_detail_read(self):
        tray = Mock(_stopped=False, waiting=set(), active_rows=[])
        tray.window_host.isVisible.return_value = False
        tray._activity_summary = usage_tray.UsageTray._activity_summary
        item = dict(turn="demo", status="running", waiting=1, steps=["a"])
        tray.service.activity_feed.return_value = dict(activity=[item])
        usage_tray.UsageTray._refresh_activity(tray, notify=True, detailed=False)
        tray.service.activity_feed.assert_called_once_with(tray=True)
        tray._ensure_panel.assert_not_called()
        tray.notify.assert_called_once()
        self.assertEqual(tray.waiting, {"demo"})
        self.assertNotIn("steps", tray.active_rows[0])
        tray.service.activity_feed.return_value = dict(activity=[item], items=[{"id": 1}])
        usage_tray.UsageTray._refresh_activity(tray, notify=False, detailed=True)
        tray._ensure_panel.assert_called_once_with()
        tray._update_panel.assert_called_once_with([item], True)
        self.assertEqual(tray.all_requests, [{"id": 1}])

    def test_background_health_result_does_not_require_dialog_controls(self):
        state = Mock(_stopped=False, generation=4, _controls_ready=False, opened_at=None,
                     active_errors={}, warned_until=0)
        state.render_status = lambda: diagnostics.ConnectionSettings.render_status(state)
        data = dict(codex=(0, "ok"), agy=("local", "ok"), dot="ok", proxy="ok")
        diagnostics.ConnectionSettings.display(state, 4, data)
        self.assertEqual(state.exe, "local")
        self.assertEqual(state.snapshot_lines[0], ("Codex", "ok"))
        self.assertFalse(state.busy)
        state.launch.setEnabled.assert_not_called()
        state.status.setText.assert_not_called()
