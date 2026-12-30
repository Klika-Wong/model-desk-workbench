"""Default Web/native entry alignment and read-only bridge checks.

Offscreen Qt + temporary directories + temporary QSettings. No model calls and
no real Gateway. WebEngine presence is probed; when present the WebShellWindow
branch is exercised for real (never silently skipped).
"""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parent
ROOT = CORE.parent
APP_DIR = ROOT / "桌面程序"
for path in (str(CORE), str(APP_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import os  # noqa: E402
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QLabel
except ImportError as exc:  # pragma: no cover
    raise unittest.SkipTest("PySide6 desktop runtime unavailable") from exc

from call_ledger import CallLedger  # noqa: E402
from context_archive import ContextArchive  # noqa: E402
from model_pool import ModelPoolStore  # noqa: E402


WEBENGINE_AVAILABLE = all(
    importlib.util.find_spec(name) is not None
    for name in ("PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineCore", "PySide6.QtWebChannel")
)


def pool_entry(entry_id, host="workbuddy", model="real-model", enabled=True):
    return {
        "id": entry_id, "host": host, "native_model": model, "account_ref": "fixture-account",
        "enabled": enabled, "priority": 7, "capabilities": {},
        "quota_status": "unknown", "quota_source": "fixture", "quota_updated_at": "2026-12-02T00:00:00+00:00",
    }


class ShellAlignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        settings_dir = Path(self.tmp.name) / "settings"
        settings_dir.mkdir()
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(settings_dir))
        self.project = Path(self.tmp.name) / "proj"
        self.project.mkdir()

    def test_webengine_probe_is_reported(self):
        """The suite must not silently pass when WebEngine is missing."""
        self.assertTrue(WEBENGINE_AVAILABLE, "PySide6 WebEngine modules are missing; Web branch cannot be verified")

    def test_v6_context_menu_has_no_browser_navigation(self):
        from PySide6.QtWebEngineCore import QWebEnginePage
        from v6_window import make_workbench_context_menu

        page = QWebEnginePage()
        menu = make_workbench_context_menu(page, None)
        labels = [action.text() for action in menu.actions() if not action.isSeparator()]
        self.assertTrue(any("复制" in label for label in labels), labels)
        self.assertIn("刷新工作台", labels)
        for forbidden in ("Back", "Forward", "Save page", "View page source", "Reload"):
            self.assertNotIn(forbidden, labels)
        menu.deleteLater()
        page.deleteLater()

    def test_bridge_reads_pool_context_and_stages_without_model_calls(self):
        from web_shell import WorkbenchBridge
        ModelPoolStore(self.project).upsert_entry(pool_entry("wb-1"))
        archive = ContextArchive(self.project)
        block = archive.capture("上下文原文")
        archive.compress([block["id"]], "T1 摘要")
        opened = []
        bridge = WorkbenchBridge(self.project, lambda: opened.append(True))
        summary = json.loads(bridge.projectSummary())
        self.assertEqual(summary["model_pool"]["enabled"], 1)
        self.assertEqual(summary["model_pool"]["by_host"]["workbuddy"]["total"], 1)
        self.assertEqual(summary["memory"]["tier_counts"], {"0": 1, "1": 1, "2": 0, "3": 0})
        self.assertEqual(summary["memory"]["token_quality"], "unknown")
        self.assertIn("不是原生 Token", summary["memory"]["note"])
        self.assertTrue(summary["stages"]["available"])
        self.assertIn("协作交互池", summary["native_entries"]["model_pool"])
        self.assertIn("协作阶段", summary["native_entries"]["stages"])
        bridge.openNativeWorkbench()
        self.assertEqual(opened, [True])

    def test_bridge_is_project_bound_and_read_only(self):
        from web_shell import WorkbenchBridge
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        ModelPoolStore(other).upsert_entry(pool_entry("other-1", model="other-model"))
        bridge = WorkbenchBridge(self.project, lambda: None)
        summary = json.loads(bridge.projectSummary())
        self.assertEqual(summary["model_pool"]["total"], 0)
        self.assertNotIn("other-model", json.dumps(summary, ensure_ascii=False))
        info = json.loads(bridge.projectInfo())
        self.assertTrue(info["read_only"])
        self.assertEqual(info["native_entry"], "openNativeWorkbench")

    def test_web_shell_open_native_return_and_close_is_clean(self):
        from web_shell import WebShellWindow
        from main import WorkbenchMainWindow
        created = []

        def factory(project):
            window = WorkbenchMainWindow(initial_root=Path(project))
            created.append(window)
            return window

        shell = WebShellWindow(self.project, factory)
        self.assertEqual(shell.native_window, None)
        shell.open_native_workbench()
        self.assertEqual(len(created), 1)
        native = created[0]
        self.assertTrue(native.isVisible())
        self.assertEqual(native.get_active_project(), str(self.project.resolve()))

        shell.open_native_workbench()
        self.assertEqual(len(created), 1, "reopening must reuse the same native window")
        self._await_close(native)
        shell.close()
        self.assertFalse(shell.isVisible())
        self.assertFalse(native.isVisible())

    def test_web_shell_bridge_all_entries_reachable(self):
        from web_shell import WebShellWindow
        from main import WorkbenchMainWindow
        shell = WebShellWindow(self.project, lambda project: WorkbenchMainWindow(initial_root=Path(project)))
        shell.open_native_workbench()
        native = shell.native_window
        self.assertGreaterEqual(native.stack.count(), 5)
        titles = list(native.PAGE_TITLES)
        self.assertIn("协作交互池", titles)
        self.assertIn("任务与阶段", titles)
        self.assertIn("记忆架构", titles)
        self.assertIsNotNone(native.settings_panel)
        self.assertIsNotNone(native.pool_panel)
        self.assertIsNotNone(native.memory_panel.context_status)
        shell.close()

    def _run_main_with_fakes(self, argv, web_factory, native_factory, fail_web_import=False):
        """Exercise main.main() without creating a second QApplication."""
        import builtins
        import main

        # WorkerExitGuard needs a real QObject parent. Keep the suite's one
        # QApplication and intercept the event loop and global style changes.
        self.enterContext(patch.object(self.app, "exec", return_value=0))
        self.enterContext(patch.object(self.app, "setStyleSheet"))
        seen = {"web": False, "native": False}
        # Each case owns its fake window; a running desktop must not intercept its startup.
        if sys.platform == "win32":
            self.enterContext(patch("win32event.CreateEvent", return_value=None))
            self.enterContext(patch("win32api.GetLastError", return_value=0))
        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name in ("web_shell", "v6_window") and fail_web_import:
                raise ImportError("No module named 'PySide6.QtWebEngineWidgets'")
            return real_import(name, *args, **kwargs)

        def web(project, factory):
            seen["web"] = True
            return web_factory(project, factory)

        def native(*args, **kwargs):
            seen["native"] = True
            return native_factory(*args, **kwargs)

        with patch.object(sys, "argv", argv), patch.object(main, "QApplication", return_value=self.app):
            with patch.object(main, "WorkbenchMainWindow", native):
                with patch.object(builtins, "__import__", fake_import):
                    with patch.dict(sys.modules, {"web_shell": type(sys)("web_shell"), "v6_window": type(sys)("v6_window")}):
                        sys.modules["web_shell"].WebShellWindow = web
                        sys.modules["v6_window"].WorkbenchV6Window = lambda project: web(project, None)
                        rc = main.main()
        return rc, seen

    def test_default_main_entry_prefers_v6_when_available(self):
        import main
        seen = {}
        class FakeShell:
            def __init__(self, project, native_factory):
                seen["project"] = project
                seen["factory"] = native_factory
            def show(self):
                seen["shown"] = True
        def web(project, factory):
            return FakeShell(project, factory)
        def native(*args, **kwargs):
            self.fail("native window must not be created on the default web branch")
        rc, which = self._run_main_with_fakes(["main.py"], web, native)
        self.assertEqual(rc, 0)
        self.assertTrue(which["web"] and not which["native"])
        self.assertTrue(seen.get("shown"))
        self.assertEqual(Path(seen["project"]).resolve(), ROOT.resolve())
        self.assertIsNone(seen["factory"])

    def test_v5_flag_preserves_legacy_web_shell(self):
        seen = {}
        class FakeShell:
            def show(self):
                seen["shown"] = True
        def web(project, factory):
            self.assertTrue(callable(factory))
            return FakeShell()
        rc, which = self._run_main_with_fakes(["main.py", "--v5-web"], web, lambda: self.fail("unexpected native"))
        self.assertEqual(rc, 0)
        self.assertTrue(which["web"] and seen["shown"])

    def test_native_flag_uses_workbench_main_window(self):
        seen = {}
        class FakeNative:
            def __init__(self, *args, **kwargs):
                seen["init"] = True
            def show(self):
                seen["shown"] = True
        def native(*args, **kwargs):
            return FakeNative(*args, **kwargs)
        def web(*_args):
            self.fail("web shell must not be created with --native")
        rc, which = self._run_main_with_fakes(["main.py", "--native"], web, native)
        self.assertEqual(rc, 0)
        self.assertTrue(which["native"] and not which["web"])
        self.assertTrue(seen.get("init") and seen.get("shown"))

    def test_missing_webengine_degrades_to_native_without_crash(self):
        """Simulate Essentials-only: default startup must still open native window."""
        seen = {}
        class FakeNative:
            def __init__(self, *args, **kwargs):
                seen["init"] = True
            def show(self):
                seen["shown"] = True
        def native(*args, **kwargs):
            return FakeNative(*args, **kwargs)
        def web(*_args):
            self.fail("web shell import must fail on this branch")
        rc, which = self._run_main_with_fakes(["main.py"], web, native, fail_web_import=True)
        self.assertEqual(rc, 0)
        self.assertTrue(which["native"] and not which["web"])
        self.assertTrue(seen.get("init") and seen.get("shown"))

    def test_pool_audit_shows_requested_applied_and_failover_chain(self):
        """Display layer consumes the fixed contract wherever it is persisted today."""
        from panels_pool import CollaborationPoolPanel

        route_call = {
            "metadata": {
                "attempt": 2,
                "requested_config": {
                    "host": "workbuddy", "model": "requested-model", "effort": "high",
                    "account_ref": "fixture-account", "allow_failover": True,
                },
            },
            "result": {
                "applied_config": {"host": "workbuddy", "model": "applied-model", "effort": "high",
                                   "account_ref": "fixture-account"},
                "logical_call_id": "logical-1",
                "failover_attempts": [
                    {"attempt": 1, "entry_id": "wb-a", "host": "workbuddy", "model": "a-model",
                     "account_ref": "account-a", "outcome": "failed", "failure_kind": "quota_exhausted",
                     "reason": "fixture quota exhausted"},
                ],
            },
        }
        extracted = CollaborationPoolPanel._extract_route(route_call)
        self.assertEqual(extracted["requested_config"]["model"], "requested-model")
        self.assertEqual(extracted["applied_config"]["model"], "applied-model")
        self.assertEqual(extracted["logical_call_id"], "logical-1")
        self.assertEqual(extracted["attempt"], 2)
        self.assertEqual(extracted["failover_attempts"][0]["failure_kind"], "quota_exhausted")

        panel = CollaborationPoolPanel(lambda: str(self.project))
        selected = panel._actor_by_id(panel.selected_actor_id)
        selected["route"] = extracted
        panel._render_audit()
        text = panel.audit_detail.text()
        self.assertIn("请求配置", text)
        self.assertIn("requested-model", text)
        self.assertIn("applied-model", text)
        self.assertIn("quota_exhausted", text)
        self.assertIn("fixture quota exhausted", text)

        # Missing contract fields are shown as unknown, never fabricated.
        self.assertIsNone(CollaborationPoolPanel._extract_route({"metadata": {}, "result": {}}))
        panel.close()

    def test_native_dock_default_expanded_fullscreen_and_collapse_bar(self):
        from PySide6.QtCore import QSize
        from main import WorkbenchMainWindow

        win = WorkbenchMainWindow(initial_root=self.project)
        win.show()
        self.app.processEvents()

        # 1. Default expanded without inflating window height
        self.assertTrue(win._dock_expanded)
        self.assertTrue(win.dock_body.isVisible())
        self.assertFalse(win._dock_fullscreen)
        win_h = win.height()

        # 2. Normal height adjustment keeps bottom anchored & compresses top stack without growing window
        win._dock_height = 300
        win._apply_dock_state(save=False)
        self.app.processEvents()
        self.assertEqual(win.height(), win_h)
        sizes_before_fs = list(win.work_splitter.sizes())
        self.assertGreaterEqual(sizes_before_fs[1], 290)
        stack_size_before_fs = QSize(win.stack.width(), win.stack.height())

        # 3. One-click fullscreen covers right_pane while keeping top UI layout size intact
        win.dock_fullscreen_btn.click()
        self.app.processEvents()
        self.assertTrue(win._dock_fullscreen)
        self.assertEqual(win.bottom_dock.geometry(), win.right_pane.rect())
        self.assertEqual(win.stack.size(), stack_size_before_fs)
        self.assertIn("退出全屏", win.dock_collapse_bar_btn.text())

        # 4. Long down-bar click exits fullscreen and restores original size/height
        win.dock_collapse_bar_btn.click()
        self.app.processEvents()
        self.assertFalse(win._dock_fullscreen)
        self.assertTrue(win._dock_expanded)
        self.assertEqual(win.work_splitter.sizes(), sizes_before_fs)
        self.assertIn("收起终端", win.dock_collapse_bar_btn.text())

        # 5. Long down-bar click in normal expanded state collapses dock
        win.dock_collapse_bar_btn.click()
        self.app.processEvents()
        self.assertFalse(win._dock_expanded)
        self.assertFalse(win.dock_body.isVisible())
        self.assertEqual(win.height(), win_h)
        self.assertIn("展开终端", win.dock_collapse_bar_btn.text())
        self._await_close(win)

    def _await_close(self, win):
        # closeEvent defers closure while the workspace scan owns its SQLite writer.
        import time
        win.close()
        deadline = time.monotonic() + 15
        while win.isVisible() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.025)
        self.assertFalse(win.isVisible(), "background work did not finish before cleanup")

    def test_web_shell_prototype_dock_default_open_fullscreen_and_down_bar(self):
        from PySide6.QtCore import QEventLoop, QTimer
        from PySide6.QtWebEngineCore import QWebEnginePage
        from web_shell import WebShellWindow

        shell = WebShellWindow(self.project, lambda _p: None)
        js_errors = []

        def on_console(level, msg, line, source):
            if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
                js_errors.append(f"{source}:{line} {msg}")

        shell.view.page().javaScriptConsoleMessage = on_console

        loop = QEventLoop()
        loaded = {"ok": False}

        def on_finished(ok):
            loaded["ok"] = bool(ok)
            loop.quit()

        shell.view.loadFinished.connect(on_finished)
        QTimer.singleShot(10000, loop.quit)
        shell.show()
        loop.exec()
        self.assertTrue(loaded["ok"], "prototype_v5.html failed to load")

        def run_js(script):
            res_box = {}
            ev = QEventLoop()
            shell.view.page().runJavaScript(
                f"JSON.stringify(({script}))",
                lambda val: (res_box.setdefault("v", val), ev.quit()),
            )
            QTimer.singleShot(5000, ev.quit)
            ev.exec()
            raw = res_box.get("v")
            return json.loads(raw) if isinstance(raw, str) else raw

        # Wait for web_shell.py async livebar injection to settle
        for _ in range(30):
            if run_js("!!document.querySelector('.shell-livebar')"):
                break
            wait_ev = QEventLoop()
            QTimer.singleShot(50, wait_ev.quit)
            wait_ev.exec()

        # 1. Default open & down-bar / fullscreen button present
        init_state = run_js("""
            (function(){
              var d = document.getElementById('bottomDock');
              var p = document.querySelector('.page.on');
              var m = document.querySelector('.main');
              return {
                hasOpen: d.classList.contains('open'),
                hasFs: d.classList.contains('is-fullscreen'),
                downText: document.getElementById('dockDownBtn').textContent.trim(),
                hasFsBtn: !!document.getElementById('dockFullscreenBtn'),
                pageH: p ? p.getBoundingClientRect().height : 0,
                mainH: m ? m.getBoundingClientRect().height : 0,
                winH: window.innerHeight
              };
            })()
        """)
        self.assertTrue(init_state["hasOpen"])
        self.assertFalse(init_state["hasFs"])
        self.assertTrue(init_state["hasFsBtn"])
        self.assertIn("收起终端", init_state["downText"])

        # 2. Click fullscreen: covers .main, preserves .page.on height
        fs_state = run_js("""
            (function(){
              document.getElementById('dockFullscreenBtn').click();
              var d = document.getElementById('bottomDock');
              var p = document.querySelector('.page.on');
              var m = document.querySelector('.main');
              return {
                hasFs: d.classList.contains('is-fullscreen'),
                dockH: d.getBoundingClientRect().height,
                mainH: m.getBoundingClientRect().height,
                pageH: p ? p.getBoundingClientRect().height : 0,
                downText: document.getElementById('dockDownBtn').textContent.trim()
              };
            })()
        """)
        self.assertTrue(fs_state["hasFs"])
        self.assertAlmostEqual(fs_state["dockH"], fs_state["mainH"], delta=2.0)
        self.assertAlmostEqual(fs_state["pageH"], init_state["pageH"], delta=1.5)
        self.assertIn("退出全屏", fs_state["downText"])

        # 3. Click down-bar in fullscreen: exits fullscreen & restores open state
        restored_state = run_js("""
            (function(){
              document.getElementById('dockDownBtn').click();
              var d = document.getElementById('bottomDock');
              var p = document.querySelector('.page.on');
              return {
                hasFs: d.classList.contains('is-fullscreen'),
                hasOpen: d.classList.contains('open'),
                pageH: p ? p.getBoundingClientRect().height : 0,
                downText: document.getElementById('dockDownBtn').textContent.trim()
              };
            })()
        """)
        self.assertFalse(restored_state["hasFs"])
        self.assertTrue(restored_state["hasOpen"])
        self.assertAlmostEqual(restored_state["pageH"], init_state["pageH"], delta=1.5)
        self.assertIn("收起终端", restored_state["downText"])

        # 4. Click down-bar in normal expanded mode: collapses dock without growing window
        collapsed_state = run_js("""
            (function(){
              document.getElementById('dockDownBtn').click();
              var d = document.getElementById('bottomDock');
              return {
                hasOpen: d.classList.contains('open'),
                winH: window.innerHeight,
                downText: document.getElementById('dockDownBtn').textContent.trim()
              };
            })()
        """)
        self.assertFalse(collapsed_state["hasOpen"])
        self.assertEqual(collapsed_state["winH"], init_state["winH"])
        self.assertIn("展开终端", collapsed_state["downText"])
        self.assertEqual(js_errors, [], f"Unexpected JS console errors: {js_errors}")
        shell.close()

    def test_web_shell_live_models_efforts_and_gated_dispatch(self):
        from model_cards import ModelCardsStore
        from web_shell import WebShellWindow, WorkbenchBridge

        ModelCardsStore(self.project).upsert_card({
            "id": "cx-test", "host": "codex", "model": "gpt-6-astra", "tier": "flagship", "enabled": True,
        })
        ModelCardsStore(self.project).upsert_card({
            "id": "gem-off", "host": "gemini", "model": "gemini-3.1-flash-lite", "tier": "fast", "enabled": False,
        })

        bridge = WorkbenchBridge(self.project, lambda: None)
        models = json.loads(bridge.availableModels())
        cx = next(m for m in models if m["host"] == "codex" and m["model"] == "gpt-6-astra")
        self.assertTrue(cx["dispatch_allowed"])
        self.assertEqual(cx["efforts"], ["low", "medium", "high"])
        gem = next(m for m in models if m["host"] == "gemini")
        self.assertFalse(gem["dispatch_allowed"])

        blocked = json.loads(bridge.dispatchSingleTask("gemini", "gemini-3.1-flash-lite", "medium", "hi"))
        self.assertFalse(blocked["accepted"])

        shell = WebShellWindow(self.project, lambda p: None)
        self.addCleanup(shell.close)
        js_errors = []
        orig_console = shell.page.javaScriptConsoleMessage

        def capture_console(level, message, line_number, source_id):
            if "Error" in str(level):
                js_errors.append(f"{source_id}:{line_number} {message}")
            orig_console(level, message, line_number, source_id)

        shell.page.javaScriptConsoleMessage = capture_console
        loaded = []
        shell.view.loadFinished.connect(lambda ok: loaded.append(ok))
        shell.show()
        from PySide6.QtTest import QTest
        for _ in range(120):
            if loaded:
                break
            QTest.qWait(50)
        self.assertEqual(loaded, [True])

        state = {}
        for _ in range(30):
            QTest.qWait(150)
            res_box = []
            shell.page.runJavaScript("""
                (function(){
                  var m = document.getElementById('shellModelMatrix');
                  var nb = document.getElementById('shellOpenNativeBtn');
                  var hs = document.getElementById('shellDispatchHost');
                  var es = document.getElementById('shellDispatchEffort');
                  if (!m || !hs || !es) return null;
                  hs.value = 'codex';
                  hs.dispatchEvent(new Event('change'));
                  return JSON.stringify({
                    matrixText: m.textContent,
                    hasNativeBtn: !!nb,
                    efforts: Array.from(es.options).map(function(o){return o.value;})
                  });
                })()
            """, lambda v: res_box.append(v))
            for _ in range(30):
                if res_box:
                    break
                QTest.qWait(20)
            if res_box and res_box[0]:
                state = json.loads(res_box[0])
                break

        self.assertTrue(state.get("hasNativeBtn"))
        self.assertIn("gpt-6-astra", state.get("matrixText", ""))
        self.assertEqual(state.get("efforts"), ["low", "medium", "high"])
        self.assertEqual(js_errors, [], f"Unexpected JS console errors: {js_errors}")
        shell.close()


if __name__ == "__main__":
    unittest.main()
