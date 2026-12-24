"""Offline tests for the fixed-project single-run loop and its desktop entry."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
CORE = Path(__file__).resolve().parent
ROOT = CORE.parent
for path in (str(CORE), str(ROOT / "桌面程序")):
    if path not in sys.path:
        sys.path.insert(0, path)

from call_ledger import CallLedger  # noqa: E402
from model_cards import ModelCardsStore  # noqa: E402
from project_connector import Exchange  # noqa: E402
import single_run  # noqa: E402
import stage_executors  # noqa: E402

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError as exc:  # pragma: no cover
    raise unittest.SkipTest("PySide6 desktop runtime unavailable") from exc

from panels_tasks_clean import TasksCleanPanel  # noqa: E402


def card(host, model, enabled=True, **extra):
    data = {
        "id": f"{host}-{model}".replace("/", "-"),
        "host": host,
        "model": model,
        "tier": "standard",
        "default_effort": "medium",
        "enabled": enabled,
    }
    data.update(extra)
    return data


def write_cards(root: Path, cards: list[dict]) -> None:
    folder = root / ".workbench"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "models.json").write_text(
        json.dumps({"updated_at": "2026-12-02T00:00:00+00:00", "cards": cards},
                   ensure_ascii=False),
        encoding="utf-8",
    )


class RecordingRunner:
    def __init__(self, result=None, error=None, on_call=None):
        self.result = result or {
            "ok": True,
            "output": "fixture output",
            "usage": {"input_tokens": None, "output_tokens": None},
        }
        self.error = error
        self.on_call = on_call
        self.calls: list[dict] = []

    def __call__(self, project_root, stage, handoff, **kwargs):
        self.calls.append(dict(project_root=str(project_root), stage=dict(stage),
                               kwargs=dict(kwargs)))
        if self.on_call is not None:
            self.on_call(project_root, stage, kwargs)
        if self.error is not None:
            raise self.error
        return dict(self.result)


class SingleRunCoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.settings_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.settings_tmp.cleanup)
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                          self.settings_tmp.name)
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope,
                          self.settings_tmp.name)
        write_cards(self.root, [
            card("codex", "gpt-6-astra"),
            card("opencode", "opencode-go/deepseek-v4.1-flash"),
            card("workbuddy", "hy4flash"),
        ])
        self.store = ModelCardsStore(self.root)

    def _run(self, host, model, runner, **values):
        return single_run.run_single(
            self.root, host=host, model=model, prompt="做一件小事",
            runner=runner, **values,
        )

    # ------------------------------------------------------------------ #
    # Gate
    # ------------------------------------------------------------------ #
    def test_gate_denial_creates_no_task_call_or_process(self):
        write_cards(self.root, [card("codex", "gpt-6-astra", enabled=False)])
        runner = RecordingRunner()
        result = self._run("codex", "gpt-6-astra", runner)
        self.assertFalse(result["allowed"])
        self.assertFalse(result["started"])
        self.assertIn("模型卡已禁用", result["reason"])
        self.assertEqual(runner.calls, [])
        self.assertFalse((self.root / ".workbench-connector").exists())

    def test_unknown_model_is_refused_without_bookkeeping(self):
        runner = RecordingRunner()
        result = self._run("codex", "never-registered", runner)
        self.assertFalse(result["allowed"])
        self.assertEqual(runner.calls, [])
        self.assertFalse((self.root / ".workbench-connector").exists())

    # ------------------------------------------------------------------ #
    # Codex / OpenCode / WorkBuddy association
    # ------------------------------------------------------------------ #
    def test_each_host_links_task_call_and_stops_at_review(self):
        cases = [
            ("codex", "gpt-6-astra", {"ok": True, "output": "codex done",
                                      "usage": {"input_tokens": None, "output_tokens": None}}),
            ("opencode", "opencode-go/deepseek-v4.1-flash",
             {"ok": True, "output": "opencode done",
              "usage": {"input_tokens": 0, "output_tokens": 7}}),
            ("workbuddy", "hy4flash", {"ok": True, "output": "workbuddy done",
                                       "usage": {"input_tokens": None, "output_tokens": None}}),
        ]
        for host, model, fixture in cases:
            with self.subTest(host=host):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                root = Path(tmp.name).resolve()
                write_cards(root, [
                    card("codex", "gpt-6-astra"),
                    card("opencode", "opencode-go/deepseek-v4.1-flash"),
                    card("workbuddy", "hy4flash"),
                ])
                runner = RecordingRunner(fixture)
                result = single_run.run_single(
                    root, host=host, model=model, prompt="单次任务", runner=runner)

                self.assertTrue(result["allowed"])
                self.assertTrue(result["started"])
                self.assertTrue(result["ok"])
                self.assertEqual(result["outcome"], "completed")
                self.assertTrue(result["submitted"])
                self.assertFalse(result["accepted"])
                self.assertEqual(result["task_state"], "review")
                self.assertEqual(result["attempt"], 1)
                self.assertEqual(result["logical_call_id"], runner.calls[0]["stage"]["stage_id"])
                self.assertEqual(runner.calls[0]["kwargs"]["call_id"], result["call_id"])
                self.assertEqual(runner.calls[0]["kwargs"]["task_id"], result["task_id"])

                task = Exchange(root).get(result["task_id"])
                self.assertEqual(task["state"], "review")
                self.assertIsNone(task["review"])
                self.assertEqual(task["result"]["summary"], fixture["output"])

                record = CallLedger(root).get(result["call_id"])
                self.assertEqual(record["metadata"]["task_id"], result["task_id"])
                self.assertEqual(record["metadata"]["agent"], host)
                self.assertEqual(record["metadata"]["attempt"], 1)
                self.assertEqual(record["metadata"]["experiment_id"],
                                 result["logical_call_id"])
                self.assertEqual(record["result"]["outcome"], "completed")
                observations = {o["metric"]: o for o in record["result"]["observations"]}
                if host == "opencode":
                    self.assertEqual(observations["input_tokens"]["value"], 0)
                    self.assertEqual(observations["input_tokens"]["quality"], "actual")
                    self.assertEqual(observations["output_tokens"]["value"], 7)
                    self.assertEqual(observations["output_tokens"]["quality"], "actual")
                else:
                    self.assertEqual(observations["input_tokens"]["quality"], "unknown")
                    self.assertIsNone(observations["input_tokens"]["value"])
                    self.assertEqual(observations["output_tokens"]["quality"], "unknown")
                    self.assertIsNone(observations["output_tokens"]["value"])

    # ------------------------------------------------------------------ #
    # Failure paths
    # ------------------------------------------------------------------ #
    def test_execution_failure_is_ledgered_and_never_accepted(self):
        runner = RecordingRunner({"ok": False, "output": "", "error": "exit=2",
                                  "usage": {"input_tokens": None, "output_tokens": None}})
        result = self._run("codex", "gpt-6-astra", runner)
        self.assertTrue(result["started"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["outcome"], "failed")
        self.assertNotIn(result["task_state"], {"review", "accepted"})
        task = Exchange(self.root).get(result["task_id"])
        self.assertEqual(task["state"], "queued")
        self.assertIsNone(task["review"])
        record = CallLedger(self.root).get(result["call_id"])
        self.assertEqual(record["result"]["outcome"], "failed")
        self.assertFalse(record["review"])

    def test_start_failure_still_records_a_terminal_attempt(self):
        runner = RecordingRunner(error=FileNotFoundError("codex CLI not found"))
        result = self._run("codex", "gpt-6-astra", runner)
        self.assertTrue(result["started"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["outcome"], "failed")
        self.assertIn("FileNotFoundError", result["error"])
        record = CallLedger(self.root).get(result["call_id"])
        self.assertEqual(record["result"]["outcome"], "failed")
        observations = {o["metric"]: o for o in record["result"]["observations"]}
        self.assertIsNone(observations["input_tokens"]["value"])
        self.assertEqual(observations["input_tokens"]["quality"], "unknown")
        self.assertEqual(Exchange(self.root).get(result["task_id"])["state"], "queued")

    def test_user_cancel_is_interrupted_and_task_is_cancelled(self):
        def cancel(project_root, stage, kwargs):
            kwargs["cancel_event"].set()
            raise single_run.SingleRunCancelled("用户点击停止")

        runner = RecordingRunner(on_call=cancel)
        result = self._run("opencode", "opencode-go/deepseek-v4.1-flash", runner)
        self.assertTrue(result["started"])
        self.assertFalse(result["ok"])
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["outcome"], "interrupted")
        self.assertEqual(result["task_state"], "cancelled")
        task = Exchange(self.root).get(result["task_id"])
        self.assertEqual(task["state"], "cancelled")
        self.assertEqual(task["review"]["verdict"], "cancelled")
        record = CallLedger(self.root).get(result["call_id"])
        self.assertEqual(record["result"]["outcome"], "interrupted")
        self.assertIsNone(record["review"])

    def test_cancel_before_run_is_recorded_without_starting_the_runner(self):
        runner = RecordingRunner()
        session = single_run.SingleRunSession(
            self.root, host="codex", model="gpt-6-astra", prompt="取消测试",
            runner=runner)
        session.cancel("运行前取消")
        result = session.run()
        self.assertFalse(result["ok"])
        self.assertEqual(result["outcome"], "interrupted")
        self.assertEqual(runner.calls, [])
        record = CallLedger(self.root).get(result["call_id"])
        self.assertEqual(record["result"]["outcome"], "interrupted")

    # ------------------------------------------------------------------ #
    # Idempotency and project binding
    # ------------------------------------------------------------------ #
    def test_submission_failure_is_visible_even_on_repeated_call_id(self):
        runner = RecordingRunner({"ok": True, "output": "fixture"})
        with patch.object(Exchange, "submit", side_effect=OSError("fixture")):
            first = self._run("codex", "gpt-6-astra", runner, call_id="submit-failed")
        second = self._run("codex", "gpt-6-astra", runner, call_id="submit-failed")
        for result in (first, second):
            self.assertFalse(result["ok"])
            self.assertEqual(result["outcome"], "completed")
            self.assertEqual(result["task_state"], "cancelled")
        self.assertTrue(second["duplicate"])
        self.assertEqual(len(runner.calls), 1)

    def test_same_call_id_is_never_executed_or_finished_twice(self):
        first_runner = RecordingRunner({"ok": True, "output": "first",
                                        "usage": {"input_tokens": None,
                                                  "output_tokens": None}})
        first = self._run("codex", "gpt-6-astra", first_runner,
                          call_id="fixed-call-id")
        self.assertTrue(first["ok"])
        second_runner = RecordingRunner(error=AssertionError("must not run"))
        second = self._run("codex", "gpt-6-astra", second_runner,
                           call_id="fixed-call-id")
        self.assertTrue(second["duplicate"])
        self.assertFalse(second["started"])
        self.assertEqual(second_runner.calls, [])
        self.assertEqual(second["task_id"], first["task_id"])
        records = CallLedger(self.root).export()["calls"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["result"]["outcome"], "completed")
        self.assertEqual(len(Exchange(self.root).list_tasks(limit=None)), 1)

    def test_session_run_is_idempotent(self):
        runner = RecordingRunner()
        session = single_run.SingleRunSession(
            self.root, host="codex", model="gpt-6-astra", prompt="只运行一次",
            runner=runner)
        first = session.run()
        second = session.run()
        self.assertEqual(first, second)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(len(CallLedger(self.root).export()["calls"]), 1)

    def test_project_switch_during_run_keeps_original_project(self):
        other = self.root.parent / (self.root.name + "-other")
        other.mkdir(exist_ok=True)
        self.addCleanup(lambda: __import__("shutil").rmtree(other, ignore_errors=True))
        write_cards(other, [card("codex", "gpt-6-astra")])
        current = self.root

        def switch(project_root, stage, kwargs):
            nonlocal current
            current = other

        runner = RecordingRunner(on_call=switch)
        result = self._run("codex", "gpt-6-astra", runner)
        self.assertEqual(current, other)
        self.assertTrue(result["ok"])
        self.assertEqual(Exchange(self.root).get(result["task_id"])["state"], "review")
        self.assertEqual(CallLedger(self.root).get(result["call_id"])["result"]["outcome"],
                         "completed")
        self.assertFalse((other / ".workbench-connector").exists())

    def test_workbuddy_adapter_reuses_the_existing_stage_executor(self):
        fixture = {"ok": True, "output": "adapter ok",
                   "usage": {"input_tokens": None, "output_tokens": None}}
        with patch.object(stage_executors, "run_workbuddy_stage",
                          return_value=dict(fixture)) as runner:
            result = self._run("workbuddy", "hy4flash", None)
        self.assertTrue(result["ok"])
        runner.assert_called_once()
        _args, kwargs = runner.call_args
        self.assertIsNotNone(kwargs["ledger"])
        self.assertEqual(kwargs["call_id"], result["call_id"])
        self.assertEqual(kwargs["task_id"], result["task_id"])
        self.assertEqual(kwargs["attempt"], 1)


class TasksPanelSingleRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "a"
        self.other = Path(self.tmp.name).resolve() / "b"
        self.root.mkdir()
        self.other.mkdir()
        for root in (self.root, self.other):
            write_cards(root, [card("workbuddy", "hy4flash")])
        self.settings_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.settings_tmp.cleanup)
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                          self.settings_tmp.name)
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope,
                          self.settings_tmp.name)
        self.current = self.root

    def test_workbuddy_panel_runs_in_background_and_shows_links(self):
        panel = TasksCleanPanel(lambda: self.current)
        self.addCleanup(panel.close)
        panel.host_cb.setCurrentText("WorkBuddy")
        panel.model_cb.clear()
        panel.model_cb.addItem("hy4flash")
        panel.prompt_input.setText("面板单次 WorkBuddy")

        def runner(project_root, stage, handoff, **kwargs):
            self.current = self.other  # simulate a project switch mid-run
            return {"ok": True, "output": "panel done",
                    "usage": {"input_tokens": None, "output_tokens": None}}

        with patch.object(single_run, "default_runner", side_effect=runner):
            panel._start_run()
            self.assertIsNotNone(panel.run_thread)
            for _ in range(1200):
                QTest.qWait(10)
                if panel.run_thread is None and "task_id=" in panel.link_label.text():
                    break
            if panel.run_thread is not None:
                panel.run_thread.wait(5000)
                QTest.qWait(50)

        self.assertIsNone(panel.run_thread)
        link = panel.link_label.text()
        self.assertIn("task_id=", link)
        self.assertIn("call_id=", link)
        self.assertIn("outcome=completed", link)
        self.assertIn("requested=", link)
        self.assertIn("applied=", link)
        self.assertIn("ledger=completed", link)
        self.assertIn("panel done", panel.console.toPlainText())

        tasks = Exchange(self.root).list_tasks(limit=None)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["state"], "review")
        self.assertFalse((self.other / ".workbench-connector").exists())

    @unittest.skipUnless(os.name == "nt", "Windows job and directory handles")
    def test_codex_stop_receipt_waits_for_detached_child(self):
        self.exercise_codex_stop(False)

    @unittest.skipUnless(os.name == "nt", "Windows job and directory handles")
    def test_codex_stop_when_parent_has_already_exited(self):
        self.exercise_codex_stop(True)

    def exercise_codex_stop(self, exit_first):
        import threading
        import shutil
        import win32api
        import win32event
        import win32job
        from task_process import TaskProcess

        work = self.root / "held"
        released = self.root / "released"
        work.mkdir()
        marker = self.root / "allow-write"
        child = self.root / "child.py"
        child.write_text(
            "import os,time\nfrom pathlib import Path\n"
            "Path('ready').write_text(str(os.getpid()))\n"
            "while not Path('../allow-write').exists(): time.sleep(.01)\n"
            "Path('late-write').touch()\ntime.sleep(10)\n", encoding="utf-8")
        parent = self.root / "parent.py"
        parent.write_text(
            "import sys,time,subprocess\n"
            "subprocess.Popen([sys.executable,'../child.py'], stdin=subprocess.DEVNULL,"
            " stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,"
            " creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS)\n"
            "from pathlib import Path\n"
            "while not Path('../exit-parent').exists(): time.sleep(.01)\n", encoding="utf-8")
        write_cards(self.root, [card("codex", "gpt-6-astra")])
        panel = TasksCleanPanel(lambda: self.root)
        self.addCleanup(panel.close)
        panel.host_cb.setCurrentText("Codex")
        panel.model_cb.setCurrentText("gpt-6-astra")
        panel.prompt_input.setText("offline process-tree check")
        entered, release = threading.Event(), threading.Event()
        original_init, original_stop, which = TaskProcess.__init__, win32job.TerminateJobObject, shutil.which
        parents = []

        def launch(proc, args, **kwargs):
            kwargs["cwd"] = str(work)
            original_init(proc, [sys.executable, str(parent)], **kwargs)
            parents.append(proc)

        def delayed_stop(job, code):
            entered.set()
            release.wait(3)
            return original_stop(job, code)

        def wait_for(condition, timeout):
            deadline = time.monotonic() + timeout
            while not condition() and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.005)
            return bool(condition())

        def reported():
            return "outcome=interrupted" in panel.link_label.text()

        with patch.object(TaskProcess, "__init__", launch), patch.object(win32job, "TerminateJobObject", delayed_stop), \
             patch("workbench_health.guard_codex"), patch.object(shutil, "which", side_effect=lambda name,*a,**k:
                    sys.executable if name == "codex" else which(name,*a,**k)):
            panel.run_btn.click()
            try:
                ready = work / "ready"
                self.assertTrue(wait_for(lambda: ready.exists() and ready.read_text().isdigit(), 6))
                handles = []
                for pid in (parents[0].pid, int(ready.read_text())):
                    handle = win32api.OpenProcess(0x100000, False, pid)
                    self.addCleanup(handle.Close)
                    handles.append(handle)
                with self.assertRaises(PermissionError):
                    work.rename(released)
                if exit_first:
                    (self.root / "exit-parent").touch()
                    self.assertTrue(wait_for(entered.is_set, 3))
                panel.stop_btn.click()
                self.assertTrue(wait_for(entered.is_set, 3))
                early = wait_for(reported, .8)
                if not early:
                    release.set()
                self.assertTrue(wait_for(reported, 4))
                exited = [win32event.WaitForSingleObject(h, 0) == 0 for h in handles]
                try:
                    work.rename(released)
                    renamed = True
                except PermissionError:
                    renamed = False
                marker.touch()
                late = wait_for(lambda: (work/"late-write").exists() or (released/"late-write").exists(), .35)
                self.assertEqual((early, exited, renamed, late), (False, [True, True], True, False))
            finally:
                release.set()
                for proc in parents:
                    proc.stop_windows_tree()
                wait_for(lambda: panel.run_thread is None, 4)
        self.assertEqual([t["state"] for t in Exchange(self.root).list_tasks(limit=None)], ["cancelled"])
        self.assertEqual([c["result"]["outcome"] for c in CallLedger(self.root).export()["calls"]], ["interrupted"])


    def test_panel_stop_button_ledgers_an_interrupted_run(self):
        panel = TasksCleanPanel(lambda: self.root)
        self.addCleanup(panel.close)
        panel.host_cb.setCurrentText("WorkBuddy")
        panel.model_cb.clear()
        panel.model_cb.addItem("hy4flash")
        panel.prompt_input.setText("可取消的面板任务")

        def runner(project_root, stage, handoff, **kwargs):
            event = kwargs.get("cancel_event")
            for _ in range(500):
                if event is not None and event.is_set():
                    return {"ok": False, "cancelled": True, "output": "",
                            "usage": {"input_tokens": None, "output_tokens": None}}
                time.sleep(0.01)
            return {"ok": True, "output": "should not finish",
                    "usage": {"input_tokens": None, "output_tokens": None}}

        with patch.object(single_run, "default_runner", side_effect=runner):
            panel._start_run()
            self.assertIsNotNone(panel.run_thread)
            for _ in range(200):
                QTest.qWait(10)
                if panel.run_session is not None and panel.run_session.call_id:
                    break
            panel._stop_run()
            for _ in range(1200):
                QTest.qWait(10)
                if panel.run_thread is None and "outcome=interrupted" in panel.link_label.text():
                    break
            if panel.run_thread is not None:
                panel.run_thread.wait(5000)
                QTest.qWait(50)

        self.assertIsNone(panel.run_thread)
        self.assertIn("outcome=interrupted", panel.link_label.text())
        tasks = Exchange(self.root).list_tasks(limit=None)
        self.assertEqual(tasks[0]["state"], "cancelled")
        record = CallLedger(self.root).export()["calls"][0]
        self.assertEqual(record["result"]["outcome"], "interrupted")
        self.assertIsNone(record["review"])


if __name__ == "__main__":
    unittest.main()
