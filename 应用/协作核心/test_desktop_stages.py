"""Exercise the Qt stage controls without launching real models."""
import io
import json
from pathlib import Path
import os
import sys
import tempfile
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "桌面程序"))
sys.path.insert(0, str(ROOT / "协作核心"))

try:
    from PySide6.QtCore import QThread
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog, QInputDialog
except ImportError as exc:
    raise SkipTest("PySide6 desktop runtime unavailable") from exc

from main import WorkbenchMainWindow
from panels_stages import NewGoalDialog
from stage_controller import StageController
import stage_executors


class DesktopStageTests(TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.window = WorkbenchMainWindow(initial_root=self.root)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.window.close)
        self.panel = self.window.stages_panel
        self.window.task_tabs.setCurrentWidget(self.panel)

    def test_close_defers_while_panel_threads_are_running(self):
        import time
        self.window.show()
        single = QThread(self.window.tasks_panel)
        scan = QThread(self.window.files_panel)
        single.start()
        scan.start()
        try:
            self.assertFalse(self.window.close())
            single.quit()
            self.assertTrue(single.wait(2000))
            QTest.qWait(200)
            self.assertTrue(self.window.isVisible())
        finally:
            for job in (single, scan):
                job.quit()
                self.assertTrue(job.wait(2000))
        deadline = time.monotonic() + 5
        while self.window.isVisible() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.025)
        self.assertFalse(self.window.isVisible())

    def test_superseded_memory_result_does_not_restart_current_query(self):
        panel = self.window.memory_panel
        with patch.object(panel, "refresh_all") as refresh:
            panel._query_finished(Mock(), panel._query_generation - 1, [], None)
        refresh.assert_not_called()

    def _new_goal(self):
        def fill(dialog):
            dialog.title.setText("草稿和复核")
            for index, (name, _, model, effort, prompt, files) in enumerate(dialog.forms, 1):
                name.setText(f"阶段 {index}")
                model.setText("test-model")
                effort.setText("medium")
                prompt.setPlainText("请按工单处理")
                files.setText(f"stage{index}.md")
            dialog.accept()
            return QDialog.DialogCode.Accepted

        with patch.object(NewGoalDialog, "exec", fill):
            self.panel.new_button.click()
        return self.panel._selection()[0]

    def _click(self, name):
        self.panel.actions[name][0].click()

    def _wait(self):
        for _ in range(200):
            if self.panel.job is None:
                return
            QTest.qWait(10)
        self.fail("stage job did not report completion")

    def test_cancel_quiet_opencode_before_it_writes_to_project(self):
        import time
        from task_process import TaskProcess
        from call_ledger import CallLedger

        ctrl = StageController(self.root)
        ctrl.create_goal("quiet", "quiet", [dict(
            stage_id="s1", title="silent CLI", executor="opencode",
            model="opencode-go/deepseek-v4.1-flash", effort="medium",
            prompt="offline", expected_artifacts=[])])
        self.panel.refresh_all()
        script = ("from pathlib import Path\nimport time\nPath('started').touch()\n"
                  "time.sleep(2)\nPath('late-write').touch()\n")
        processes = []

        def launch(_args, **kwargs):
            proc = TaskProcess([sys.executable, "-c", script], **kwargs)
            processes.append(proc)
            return proc

        with patch.object(stage_executors, "TaskProcess", launch), \
             patch.object(stage_executors, "resolve_opencode_cli", return_value=sys.executable), \
             patch("panels_stages.evaluate_dispatch", return_value={"allow": True}), \
             patch.object(QInputDialog, "getMultiLineText", return_value=("stop", True)):
            self._click("运行就绪阶段")
            deadline = time.monotonic() + 8
            try:
                while not (self.root / "started").exists() and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(.01)
                self.assertTrue((self.root / "started").exists())
                start = time.monotonic()
                self._click("取消阶段…")
            finally:
                while self.panel.job is not None and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(.01)
            elapsed = time.monotonic() - start
        self.assertIsNone(self.panel.job)
        self.assertEqual(len(processes), 1)
        self.assertIsNotNone(processes[0].poll())
        reopened = StageController(self.root)
        reopened.recover_after_restart()
        goal = reopened.get_goal("quiet")
        self.assertEqual(goal["stages"][0]["state"], "cancelled")
        self.assertEqual([d["status"] for d in goal["dispatches"]], ["cancelled"])
        self.assertFalse((self.root / "late-write").exists(), f"CLI wrote after stop ({elapsed:.3f}s)")
        self.assertEqual([c["result"]["outcome"] for c in CallLedger(self.root).export()["calls"]],
                         ["interrupted"])
        self.assertLess(elapsed, 1.5, f"stop took {elapsed:.3f}s")

    def test_codex_and_workbuddy_jobs_forward_their_stop_event(self):
        from panels_stages import StageJob
        ctrl = StageController(self.root)
        for host in ("codex", "workbuddy"):
            with self.subTest(host=host):
                ctrl.create_goal(host, host, [dict(stage_id="s1", title=host, executor=host,
                    model="fixture", effort="medium", prompt="offline", expected_artifacts=[])])
                job = StageJob(ctrl, host, "s1", self.panel)
                with patch("panels_stages.evaluate_dispatch", return_value={"allow": True}), \
                     patch.object(stage_executors, f"run_{host}_stage",
                                  return_value={"ok": True, "output": "done"}) as run:
                    job.run()
                run.assert_called_once()
                self.assertIs(run.call_args.kwargs.get("cancel_event"), job.cancel_event)


    def test_task_tab_waits_for_review_then_blocks_stale_handoff(self):
        self.assertEqual(self.window.task_tabs.tabText(1), "协作阶段")
        goal_id = self._new_goal()
        ctrl = StageController(self.root)
        self.assertEqual([s["state"] for s in ctrl.get_goal(goal_id)["stages"]], ["ready", "waiting"])

        def runner(root, stage, handoff, *, cancel_event):
            (root / "stage1.md").write_text("实测产物", encoding="utf-8")
            return {"ok": True, "output": "阶段一执行结束", "context_audit": {"block_ids": ["fixture-block"]}}

        with patch.object(stage_executors, "run_opencode_stage", side_effect=runner) as mock:
            self._click("运行就绪阶段")
            self.assertIsNotNone(self.panel.job)
            self._wait()
            mock.assert_called_once()
        self.assertEqual([s["state"] for s in ctrl.get_goal(goal_id)["stages"]], ["submitted", "waiting"])
        self.assertIn("阶段一执行结束", self.panel.output.toPlainText())
        outputs = list((self.root / ".workbench" / "stage-outputs" / goal_id / "s1").glob("*.md"))
        self.assertEqual(len(outputs), 1)
        self.assertEqual(outputs[0].read_text(encoding="utf-8"), "阶段一执行结束")
        audit = stage_executors.load_context_audit(self.root, goal_id, "s1", outputs[0].stem)
        self.assertEqual(audit["dispatch_id"], outputs[0].stem)
        self.assertEqual(audit["block_ids"], ["fixture-block"])
        self.panel.stages.setCurrentRow(1)
        self.assertFalse(self.panel.actions["运行就绪阶段"][0].isEnabled())
        self.panel.stages.setCurrentRow(0)
        with patch.object(QInputDialog, "getMultiLineText", return_value=("stage1.md", True)):
            self._click("验收通过…")
        self.assertEqual([s["state"] for s in ctrl.get_goal(goal_id)["stages"]], ["accepted", "ready"])

        self.panel.stages.setCurrentRow(1)
        (self.root / "stage1.md").write_text("变更后", encoding="utf-8")
        with patch.object(stage_executors, "run_codex_stage") as second:
            self._click("运行就绪阶段")
            self._wait()
            second.assert_not_called()
        self.assertEqual(ctrl.get_goal(goal_id)["stages"][1]["state"], "waiting")
        (self.root / "stage1.md").write_text("实测产物", encoding="utf-8")
        self._click("重新校验交接")
        self.assertEqual(ctrl.get_goal(goal_id)["stages"][1]["state"], "ready")
        with patch.object(QInputDialog, "getMultiLineText", return_value=("取消测试", True)):
            self._click("取消阶段…")
        self.assertEqual(ctrl.get_goal(goal_id)["stages"][1]["state"], "cancelled")
        self.assertFalse(self.panel.actions["运行就绪阶段"][0].isEnabled())

    def test_recovery_and_return_require_manual_intervention(self):
        goal_id = self._new_goal()
        ctrl = StageController(self.root)
        old = ctrl.acquire_dispatch(goal_id, "s1", "before-restart")
        self.panel.refresh_all()
        self.panel.recover_button.click()
        self.assertEqual(ctrl.get_goal(goal_id)["stages"][0]["state"], "pending_recovery")
        self.assertFalse(self.panel.actions["运行就绪阶段"][0].isEnabled())
        with patch.object(QInputDialog, "getMultiLineText", return_value=("确认原进程退出", True)):
            self._click("确认重新入队…")
        self.assertEqual(ctrl.get_goal(goal_id)["stages"][0]["state"], "ready")
        with patch.object(stage_executors, "run_opencode_stage", return_value={"ok": True, "output": "待修改"}):
            self._click("运行就绪阶段")
            self._wait()
        with patch.object(QInputDialog, "getMultiLineText", return_value=("缺测试依据", True)):
            self._click("退回…")
        goal = ctrl.get_goal(goal_id)
        self.assertEqual([s["state"] for s in goal["stages"]], ["failed", "waiting"])
        returned = next(d for d in goal["dispatches"] if d["dispatch_id"] != old["dispatch_id"])
        self.assertEqual((returned["status"], returned["output"], returned["error"]),
                         ("rejected", "待修改", "缺测试依据"))

    def test_workbuddy_auth_refusal_with_text_is_reported_as_failure(self):
        wb = self.root / "workbuddy"
        cli = wb / "resources/app.asar.unpacked/cli/bin/codebuddy"
        cli.parent.mkdir(parents=True)
        cli.touch()
        (wb / "WorkBuddy.exe").touch()
        profile = self.root / ".workbuddy"
        profile.mkdir()
        messages = [
            {"id": 1, "result": {}},
            {"id": 2, "result": {"sessionId": "test-only"}},
            {"id": 3, "result": {}},
            {"id": 4, "result": {}},
            {"method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Please sign in"},
            }}},
            {"id": 5, "result": {"stopReason": "refusal", "_meta": {
                "codebuddy.ai/errorMessage": json.dumps({"category": "auth"}),
            }}},
        ]
        with patch.object(stage_executors, "TaskProcess") as popen:
            proc = popen.return_value
            proc.stdout = io.StringIO("\n".join(map(json.dumps, messages)))
            proc.stdin = io.StringIO()
            result = stage_executors.run_workbuddy_acp_stage(
                self.root, {"goal_id": "goal", "stage_id": "stage", "model": "test-model",
                            "prompt": "test prompt"}, None, wb_home=str(wb), wb_profile=str(profile),
            )
        self.assertFalse(result["ok"])
        self.assertIn("WorkBuddy 未登录", result["error"])
        self.assertIsNone(result["usage"]["output_tokens"])

    def test_handoff_prompt_contains_only_relative_artifact_paths_and_digest(self):
        artifact = self.root / "draft.md"
        artifact.write_text("local contents", encoding="utf-8")
        handoff = StageController(self.root).compute_handoff("goal", "s1", ["draft.md"])
        prompt = stage_executors._stage_prompt({"prompt": "review"}, handoff)
        self.assertIn("draft.md", prompt)
        self.assertIn(handoff["handoff_sha256"], prompt)
        self.assertNotIn(str(self.root), prompt)
        self.assertNotIn("local contents", prompt)

    def test_workbuddy_gateway_acp_sse_success_close_and_ledger(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        from call_ledger import CallLedger

        recorded = {"deleted": False, "auth_ok": True, "methods": []}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer test-gw-pw":
                    recorded["auth_ok"] = False
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path == "/api/v1/health":
                    body = b'{"status":"ok"}'
                elif self.path == "/api/v1/status":
                    body = b'{"busy":false}'
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                if self.path == "/api/v1/acp/connect":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"connectionId":"conn-1","sessionToken":"tok-1"}')
                    return
                if self.path == "/api/v1/acp":
                    req = json.loads(raw)
                    method = req.get("method")
                    recorded["methods"].append(method)
                    rid = req.get("id")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    if method == "initialize":
                        ev = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1}}
                    elif method == "session/new":
                        ev = {"jsonrpc": "2.0", "id": rid, "result": {"sessionId": "sess-gw-1"}}
                    elif method == "session/set_config_option":
                        ev = {"jsonrpc": "2.0", "id": rid, "result": {}}
                    elif method == "session/prompt":
                        upd = {
                            "jsonrpc": "2.0",
                            "method": "session/update",
                            "params": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Gateway "}}},
                        }
                        upd2 = {
                            "jsonrpc": "2.0",
                            "method": "session/update",
                            "params": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "OK"}}},
                        }
                        self.wfile.write(f"event: message\ndata: {json.dumps(upd)}\n\n".encode("utf-8"))
                        self.wfile.write(f"event: message\ndata: {json.dumps(upd2)}\n\n".encode("utf-8"))
                        ev = {"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}}
                    else:
                        ev = {"jsonrpc": "2.0", "id": rid, "result": {}}
                    self.wfile.write(f"event: message\ndata: {json.dumps(ev)}\n\n".encode("utf-8"))

            def do_DELETE(self):
                if self.path == "/api/v1/acp" and self.headers.get("Acp-Connection-Id") == "conn-1":
                    recorded["deleted"] = True
                self.send_response(200)
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            res = stage_executors.run_workbuddy_gateway_stage(
                self.root,
                {"goal_id": "g-gw", "stage_id": "s1", "model": "hy4flash-free", "effort": "high", "prompt": "hi"},
                None,
                gateway_port=port,
                password="test-gw-pw",
            )
        finally:
            srv.shutdown()
            srv.server_close()

        self.assertTrue(res["ok"])
        self.assertEqual(res["output"], "Gateway OK")
        self.assertTrue(recorded["auth_ok"])
        self.assertTrue(recorded["deleted"])
        self.assertIn("session/prompt", recorded["methods"])
        rec = CallLedger(self.root).get(res["call_id"])
        self.assertEqual(rec["metadata"]["usage_profile"], "workbuddy-gateway-acp-v1")
        self.assertEqual(rec["result"]["outcome"], "completed")

    def test_workbuddy_stage_falls_back_to_stdio_when_gateway_unavailable(self):
        import workbuddy_native_stage
        with patch.object(
            stage_executors,
            "run_workbuddy_gateway_stage",
            side_effect=stage_executors.WorkbuddyGatewayError("Gateway 未就绪：缺少 CODEBUDDY_GATEWAY_PASSWORD 环境变量"),
        ), patch.object(
            workbuddy_native_stage, "available", return_value=False
        ), patch.object(
            stage_executors,
            "run_workbuddy_acp_stage",
            return_value={"ok": False, "output": "", "error": "WorkBuddy 未登录：请打开 WorkBuddy 桌面端登录后重试"},
        ):
            res = stage_executors.run_workbuddy_stage(
                self.root,
                {"goal_id": "g-fb", "stage_id": "s1", "model": "hy4flash-free", "prompt": "hi"},
                None,
            )
        self.assertFalse(res["ok"])
        self.assertIn("Gateway降级", res["error"])
        self.assertIn("缺少 CODEBUDDY_GATEWAY_PASSWORD", res["gateway_fallback_reason"])

    def test_gemini_desktop_full_roundtrip_with_clipboard_and_guardrails(self):
        from PySide6.QtWidgets import QMessageBox
        from model_cards import ModelCardsStore
        from panels_stages import DesktopResultDialog

        store = ModelCardsStore(self.root)
        cards = store.list_cards()
        if not any(c.get("host") == "gemini-desktop" and c.get("model") == "manual" and c.get("enabled") for c in cards):
            store.upsert_card({
                "card_id": "gemini-desktop-manual",
                "host": "gemini-desktop",
                "model": "manual",
                "enabled": True,
                "efforts": ["medium", "high"],
                "role": "executor",
            })

        local_app = self.root / "_local_app"
        old_exe = local_app / "Google" / "Gemini" / "app-1.2.2" / "Gemini.exe"
        new_exe = local_app / "Google" / "Gemini" / "app-1.2.3" / "Gemini.exe"
        old_exe.parent.mkdir(parents=True, exist_ok=True)
        new_exe.parent.mkdir(parents=True, exist_ok=True)
        old_exe.write_bytes(b"old")
        new_exe.write_bytes(b"new")

        def fill(dialog):
            dialog.title.setText("Gemini 桌面往返实测")
            for index, (name, executor, model, effort, prompt, files) in enumerate(dialog.forms, 1):
                name.setText(f"桌面阶段 {index}")
                executor.setCurrentText("Gemini Desktop")
                model.setCurrentText("manual")
                effort.setCurrentText("medium")
                prompt.setPlainText(f"请完成桌面阶段 {index} 的分析")
                files.setText(f"desktop_stage{index}.md")
            dialog.accept()
            return QDialog.DialogCode.Accepted

        with patch.object(NewGoalDialog, "exec", fill):
            self.panel.new_button.click()
        goal_id = self.panel._selection()[0]
        ctrl = StageController(self.root)
        self.assertEqual([s["state"] for s in ctrl.get_goal(goal_id)["stages"]], ["ready", "waiting"])

        with patch.dict(os.environ, {"LOCALAPPDATA": str(local_app)}), \
             patch("panels_stages.os.startfile", create=True) as start_mock:
            self._click("运行就绪阶段")
            start_mock.assert_called_once_with(str(new_exe))

        stage1_prompt = QApplication.clipboard().text()
        self.assertIn("请完成桌面阶段 1 的分析", stage1_prompt)
        self.assertEqual([s["state"] for s in ctrl.get_goal(goal_id)["stages"]], ["in_flight", "waiting"])
        self.assertTrue(self.panel.actions["提交桌面结果…"][0].isEnabled())
        self.assertTrue(self.panel.actions["重复制桌面提示"][0].isEnabled())
        self.assertFalse(self.panel.actions["运行就绪阶段"][0].isEnabled())

        # 剪贴板被覆盖后，点击「重复制桌面提示」可恢复
        QApplication.clipboard().setText("无关文本")
        with patch.dict(os.environ, {"LOCALAPPDATA": str(local_app)}), \
             patch("panels_stages.os.startfile", create=True) as start_mock:
            self._click("重复制桌面提示")
            start_mock.assert_called_once_with(str(new_exe))
        self.assertEqual(QApplication.clipboard().text(), stage1_prompt)

        # 弹窗防呆：剪贴板仍是提示词时不预填，误把提示词填入提交会被拦截
        dlg = DesktopResultDialog("桌面阶段 1", expected_prompt=stage1_prompt)
        self.assertEqual(dlg.result_text(), "")
        self.assertIn("阶段提示词", dlg.clipboard_note.text())
        dlg.editor.setPlainText(stage1_prompt)
        with patch.object(QMessageBox, "warning") as warn_mock:
            dlg._validate_and_accept()
            warn_mock.assert_called_once()
        self.assertEqual(dlg.result(), 0)
        dlg.close()

        # 模拟在 Gemini 复制回复后，自动预填并提交
        QApplication.clipboard().setText("Gemini 桌面版完整分析结果")

        def accept_dialog(dialog):
            self.assertEqual(dialog.result_text(), "Gemini 桌面版完整分析结果")
            dialog.accept()
            return QDialog.DialogCode.Accepted

        with patch.object(DesktopResultDialog, "exec", accept_dialog):
            self._click("提交桌面结果…")

        goal = ctrl.get_goal(goal_id)
        self.assertEqual([s["state"] for s in goal["stages"]], ["submitted", "waiting"])
        self.assertIn("用量未知", self.panel.status.text())
        self.assertEqual(goal["dispatches"][0]["usage"], {"input_tokens": None, "output_tokens": None})
        self.assertIn("Gemini 桌面版完整分析结果", self.panel.output.toPlainText())

        # 验收阶段一，并运行阶段二验证上游交接包注入桌面提示
        (self.root / "desktop_stage1.md").write_text("阶段一桌面产出", encoding="utf-8")
        with patch.object(QInputDialog, "getMultiLineText", return_value=("desktop_stage1.md", True)):
            self._click("验收通过…")
        self.assertEqual([s["state"] for s in ctrl.get_goal(goal_id)["stages"]], ["accepted", "ready"])

        self.panel.stages.setCurrentRow(1)
        with patch.dict(os.environ, {"LOCALAPPDATA": str(local_app)}), \
             patch("panels_stages.os.startfile", create=True) as start_mock:
            self._click("运行就绪阶段")
            start_mock.assert_called_once_with(str(new_exe))
        stage2_prompt = QApplication.clipboard().text()
        self.assertIn("请完成桌面阶段 2 的分析", stage2_prompt)
        self.assertIn("desktop_stage1.md", stage2_prompt)
