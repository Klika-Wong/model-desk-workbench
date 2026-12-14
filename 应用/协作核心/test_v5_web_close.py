"""Offline V5 window lifecycle with real jobs and project stores."""
import json
from pathlib import Path
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch

from test_single_run import card, write_cards, CallLedger, Exchange, QApplication
from stage_controller import StageController
from web_shell import WebShellWindow


class WebCloseTests(unittest.TestCase):
    def run_close(self, kinds, success=True):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write_cards(root, [card("codex", "gpt-6-astra")])
            window = WebShellWindow(root, lambda _: None)
            window.show()
            bridge = window.bridge
            ready = {kind: Event() for kind in kinds}
            release = {kind: Event() for kind in kinds}
            results = []
            bridge.singleRunCompleted.connect(lambda data: results.append(json.loads(data)))

            def runner(kind):
                def execute(*args, **kwargs):
                    ready[kind].set()
                    if not release[kind].wait(8):
                        raise TimeoutError("fixture not released")
                    return dict(ok=success, output="offline output", error="" if success else "offline failure")
                return execute

            def until(check):
                end = time.monotonic() + 5
                while not check() and time.monotonic() < end:
                    app.processEvents()
                    time.sleep(.005)
                self.assertTrue(check())

            jobs = []
            with patch("single_run.default_runner", runner("single")), patch("stage_executors.run_codex_stage", runner("stage")):
                try:
                    if "single" in kinds:
                        reply = json.loads(bridge.dispatchSingleTask("codex", "gpt-6-astra", "medium", "fixture"))
                        self.assertTrue(reply["accepted"], reply)
                        jobs.append(bridge._single_job)
                    if "stage" in kinds:
                        goal = json.loads(bridge.createStageGoal("goal", "codex", "gpt-6-astra", "medium", "fixture", "proof"))
                        gid = goal["goal"]["goal_id"]
                        reply = json.loads(bridge.runStage(gid, "s1"))
                        self.assertTrue(reply["accepted"], reply)
                        jobs.append(bridge._stage_job)
                    until(lambda: all(e.is_set() for e in ready.values()))
                    self.assertFalse(window.close(), "window accepted close while executor was running")
                    self.assertFalse(window.close())
                    if len(kinds) == 2:
                        release["single"].set()
                        until(lambda: bridge._single_job is None)
                        self.assertTrue(window.isVisible())
                        self.assertFalse(json.loads(bridge.dispatchSingleTask("codex", "gpt-6-astra", "medium", "late"))["accepted"])
                    for event in release.values():
                        event.set()
                    until(lambda: not window.isVisible())
                    self.assertIsNone(bridge._single_job)
                    self.assertIsNone(bridge._stage_job)
                finally:
                    for event in release.values():
                        event.set()
                    for job in jobs:
                        import shiboken6
                        if shiboken6.isValid(job):
                            job.wait(5000)
                    app.processEvents()
                    window.close()
            reopened = WebShellWindow(root, lambda _: None)
            try:
                project = reopened.bridge.project
                if "single" in kinds:
                    self.assertEqual(len(results), 1)
                    task = Exchange(project).get(results[0]["task_id"])
                    self.assertEqual(task["state"], "review" if success else "queued")
                    self.assertEqual(CallLedger(project).get(results[0]["call_id"])["result"]["outcome"],
                                     "completed" if success else "failed")
                if "stage" in kinds:
                    stage = StageController(project).get_goal(gid)["stages"][0]
                    self.assertEqual(stage["state"], "submitted" if success else "failed")
            finally:
                reopened.close()

    def test_local_navigation_without_initialized_root_is_declined(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QUrl
        from web_shell import LocalPage
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            url = QUrl.fromLocalFile(str(root / "index.html"))
            self.assertFalse(LocalPage._is_allowed_local_url(SimpleNamespace(), url))
            self.assertTrue(LocalPage._is_allowed_local_url(SimpleNamespace(allowed_root=root), url))

    def test_close_single(self):
        self.run_close(["single"])

    def test_close_stage(self):
        self.run_close(["stage"])

    def test_close_waits_for_both(self):
        self.run_close(["single", "stage"])

    def test_close_preserves_failure(self):
        self.run_close(["single", "stage"], success=False)
