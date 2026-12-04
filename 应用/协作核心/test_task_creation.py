"""Controller acceptance of task creation, retry deduplication and HTTP boundary."""
import concurrent.futures
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
CORE = Path(__file__).resolve().parent
ROOT = CORE.parent
for path in (str(CORE), str(ROOT / "桌面程序")):
    if path not in sys.path:
        sys.path.insert(0, path)

from call_ledger import CallLedger
from project_connector import ConnectorError, Exchange
import single_run
from workbench_ui import create_ui_server


class TaskCreationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        (self.root / "note.md").write_text("evidence\n", encoding="utf-8")
        (self.root / "工作台新界面").mkdir()
        self.exchange = Exchange(self.root)
        self.spec = dict(request_id="same-submission", title="定向任务", goal="检查普通文档",
                         files=["note.md"], acceptance=["独立确认文档内容"])

    def tearDown(self):
        self.temp.cleanup()

    def test_retries_return_same_task_even_after_source_changes(self):
        original = self.exchange.enqueue(**self.spec)
        (self.root / "note.md").unlink()
        self.assertEqual(self.exchange.enqueue(**self.spec)["id"], original["id"])
        self.assertEqual(len(self.exchange.list_tasks()), 1)
        self.assertEqual(original["state"], "queued")
        self.assertIsNone(original["worker"])

    def test_changed_content_with_same_identifier_refused(self):
        original = self.exchange.enqueue(**self.spec)
        with self.assertRaises(ConnectorError):
            self.exchange.enqueue(**dict(self.spec, title="changed"))
        self.assertEqual(self.exchange.get(original["id"])["body"]["title"], self.spec["title"])

    def test_simultaneous_retries_create_exactly_one_task(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda _: self.exchange.enqueue(**self.spec), range(4)))
        self.assertEqual(len({item["id"] for item in results}), 1)
        self.assertEqual(len(self.exchange.list_tasks()), 1)

    def test_deduplication_survives_restart(self):
        original = self.exchange.enqueue(**self.spec)
        self.assertEqual(Exchange(self.root).enqueue(**self.spec)["id"], original["id"])

    def test_failure_does_not_consume_submission_identifier(self):
        from evidence import EvidenceError
        with self.assertRaises(EvidenceError):
            self.exchange.enqueue(**dict(self.spec, files=["missing.md"]))
        self.assertEqual(self.exchange.enqueue(**self.spec)["state"], "queued")

    def test_http_create_retry_invalid_fields_and_cross_origin(self):
        server = create_ui_server(self.exchange, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"

        def post(body, headers=None):
            request = Request(base + "/api/workbench/tasks", data=json.dumps(body).encode(),
                headers=headers or {"Content-Type": "application/json"})
            return urlopen(request, timeout=5)

        try:
            with post(self.spec) as response:
                self.assertEqual(response.status, 201)
                task = json.load(response)["task"]
            with post(self.spec) as response:
                self.assertEqual(json.load(response)["task"]["id"], task["id"])
            cases = [(dict(self.spec, request_id="new", files=["../note.md"]), None, 400),
                     (dict(self.spec, unexpected=True), None, 400),
                     (dict(self.spec, title=" "), None, 400),
                     (self.spec, {"Content-Type": "text/plain"}, 415),
                     (self.spec, {"Content-Type": "application/json", "Origin": "https://example.invalid"}, 403)]
            for body, headers, expected in cases:
                with self.subTest(expected=expected, body=body):
                    with self.assertRaises(HTTPError) as error:
                        post(body, headers)
                    self.assertEqual(error.exception.code, expected)
            self.assertEqual(len(self.exchange.list_tasks()), 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


class SingleRunPanelClosureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtCore import QSettings
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / "proj_a"
        self.other = Path(self.temp.name).resolve() / "proj_b"
        self.root.mkdir()
        self.other.mkdir()
        cards = [{
            "id": "codex-gpt-6-astra",
            "host": "codex",
            "model": "gpt-6-astra",
            "tier": "standard",
            "default_effort": "medium",
            "enabled": True,
        }]
        for proj in (self.root, self.other):
            wb = proj / ".workbench"
            wb.mkdir(parents=True, exist_ok=True)
            (wb / "models.json").write_text(
                json.dumps({"updated_at": "2026-12-02T00:00:00+00:00", "cards": cards}, ensure_ascii=False),
                encoding="utf-8",
            )
        self.settings_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.settings_tmp.cleanup)
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, self.settings_tmp.name)
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, self.settings_tmp.name)
        self.current_project = self.root

    def _run_panel(self, runner_fn, *, stop_after_start=False):
        from PySide6.QtTest import QTest
        from panels_tasks_clean import TasksCleanPanel

        panel = TasksCleanPanel(lambda: self.current_project)
        self.addCleanup(panel.close)
        panel.host_cb.setCurrentText("Codex")
        panel.model_cb.clear()
        panel.model_cb.addItem("gpt-6-astra")
        panel.prompt_input.setText("执行单次闭环任务")

        with patch.object(single_run, "default_runner", side_effect=runner_fn):
            panel._start_run()
            self.assertIsNotNone(panel.run_thread)
            if stop_after_start:
                for _ in range(200):
                    QTest.qWait(10)
                    if panel.run_session is not None and panel.run_session.call_id:
                        break
                panel._stop_run()
            for _ in range(1200):
                QTest.qWait(10)
                if panel.run_thread is None and "task_id=" in panel.link_label.text():
                    break
            if panel.run_thread is not None:
                panel.run_thread.wait(5000)
                QTest.qWait(50)
        self.assertIsNone(panel.run_thread)
        return panel

    def test_project_pinned_at_start_and_unknown_tokens_not_fake_zero(self):
        def runner(project_root, stage, handoff, **kwargs):
            self.current_project = self.other
            return {
                "ok": True,
                "output": "completed output",
                "usage": {"input_tokens": None, "output_tokens": None},
            }

        panel = self._run_panel(runner)
        link = panel.link_label.text()
        self.assertIn("outcome=completed", link)
        self.assertIn("task_state=review", link)
        self.assertIn("待人工确认(非独立验收)", link)
        self.assertIn("tokens=in:未知/out:未知", link)
        self.assertIn("待人工确认", panel.out_title.text())

        tasks = Exchange(self.root).list_tasks(limit=None)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["state"], "review")
        self.assertFalse((self.other / ".workbench-connector").exists())

        calls = CallLedger(self.root).export()["calls"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["metadata"]["task_id"], tasks[0]["id"])
        self.assertEqual(calls[0]["result"]["outcome"], "completed")
        obs = {o["metric"]: o for o in calls[0]["result"]["observations"]}
        self.assertIsNone(obs["input_tokens"]["value"])
        self.assertEqual(obs["input_tokens"]["quality"], "unknown")
        self.assertIsNone(obs["output_tokens"]["value"])
        self.assertEqual(obs["output_tokens"]["quality"], "unknown")

    def test_start_failure_and_timeout_record_failed_ledger_and_recover_task(self):
        for exc in (FileNotFoundError("cli missing"), TimeoutError("timed out")):
            with self.subTest(exc=type(exc).__name__):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                proj = Path(tmp.name).resolve()
                wb = proj / ".workbench"
                wb.mkdir(parents=True, exist_ok=True)
                (wb / "models.json").write_text(
                    json.dumps({
                        "updated_at": "2026-12-02T00:00:00+00:00",
                        "cards": [{
                            "id": "codex-gpt-6-astra",
                            "host": "codex",
                            "model": "gpt-6-astra",
                            "tier": "standard",
                            "default_effort": "medium",
                            "enabled": True,
                        }],
                    }, ensure_ascii=False),
                    encoding="utf-8",
                )
                self.current_project = proj

                def failing_runner(project_root, stage, handoff, **kwargs):
                    raise exc

                panel = self._run_panel(failing_runner)
                link = panel.link_label.text()
                self.assertIn("outcome=failed", link)
                self.assertIn("status=已记录", link)
                self.assertIn("tokens=in:未知/out:未知", link)
                tasks = Exchange(proj).list_tasks(limit=None)
                self.assertEqual(len(tasks), 1)
                self.assertNotIn(tasks[0]["state"], {"review", "accepted"})
                calls = CallLedger(proj).export()["calls"]
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0]["result"]["outcome"], "failed")
                self.assertIsNone(calls[0]["review"])

    def test_cancel_records_interrupted_ledger_and_cancelled_task(self):
        def slow_runner(project_root, stage, handoff, **kwargs):
            ev = kwargs.get("cancel_event")
            for _ in range(500):
                if ev is not None and ev.is_set():
                    return {"ok": False, "cancelled": True, "output": "", "usage": {}}
                time.sleep(0.01)
            return {"ok": True, "output": "unexpected", "usage": {}}

        panel = self._run_panel(slow_runner, stop_after_start=True)
        link = panel.link_label.text()
        self.assertIn("outcome=interrupted", link)
        self.assertIn("task_state=cancelled", link)
        self.assertIn("status=已记录", link)
        tasks = Exchange(self.root).list_tasks(limit=None)
        self.assertEqual(tasks[0]["state"], "cancelled")
        calls = CallLedger(self.root).export()["calls"]
        self.assertEqual(calls[0]["result"]["outcome"], "interrupted")


if __name__ == "__main__":
    unittest.main()
