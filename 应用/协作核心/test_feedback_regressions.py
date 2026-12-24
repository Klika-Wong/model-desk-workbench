"""Exercise failure paths with local fixtures and no model calls."""
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Timer
import time
import unittest
from unittest.mock import Mock, patch

import stage_executors as se
from stage_controller import StageController, StageWorkflowError
import v6_runner
import workbuddy_native_stage as native


class ExecutionFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.controller = StageController(self.root)

    def test_dependency_cycle_rejected_before_persisting(self):
        stages = [dict(stage_id=s, depends_on=d, executor="fixture", model="fixture")
                  for s, d in (("first", "second"), ("second", "first"))]
        with self.assertRaises(StageWorkflowError):
            self.controller.create_goal("goal", "fixture", stages)
        self.controller.create_goal("goal", "valid", [dict(stages[0], depends_on="second"),
                                                       dict(stages[1], depends_on=None)])

    def test_accepted_stage_keeps_receipt_on_cancel(self):
        self.controller.create_goal("goal", "fixture", [
            dict(stage_id="s", executor="fixture", model="fixture")])
        self.controller.run_stage_with_runner("goal", "s", "request", lambda *_: {"ok": True})
        (self.root / "output.txt").write_text("fixture", encoding="utf8")
        self.controller.accept_stage("goal", "s", "reviewer", ["output.txt"])
        with self.assertRaises(StageWorkflowError):
            self.controller.cancel_stage("goal", "s")
        self.assertEqual(self.controller.get_goal("goal")["stages"][0]["state"], "accepted")

    def test_open_stream_cancel_does_not_wait_for_eof(self):
        cancel = Event()
        cancel.set()
        proc = Mock()
        proc.wait.return_value = 0
        queue = Mock()
        # EOF is deliberately delayed. The cancelled executor must not need it.
        queue.get.side_effect = [Empty(), ("stdout", None), ("stderr", None)]
        self.enterContext(patch.object(se, "_opencode_proxy_env", return_value={}))
        self.enterContext(patch.object(se, "resolve_opencode_cli", return_value="fixture"))
        self.enterContext(patch.object(se.mss, "build_switch_spec", return_value={"cli_args": []}))
        self.enterContext(patch.object(v6_runner, "_spawn", return_value=proc))
        self.enterContext(patch.object(v6_runner, "_readers", return_value=(queue, [])))
        kill = self.enterContext(patch.object(v6_runner, "kill_process_tree"))
        result = v6_runner.StreamingExecutor()(dict(host="opencode", model="fixture", effort="medium"),
                                               self.root, "fixture", Mock(), cancel)
        self.assertTrue(result["cancelled"])
        queue.get.assert_not_called()
        kill.assert_called_once_with(proc)

    @unittest.skipUnless(os.name == "nt", "Windows process cleanup")
    def test_taskkill_timeout_still_reaps_direct_child(self):
        proc = Mock()
        proc.poll.return_value = None
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("taskkill", 10)):
            v6_runner.kill_process_tree(proc)
        proc.kill.assert_called_once()
        self.assertTrue(proc.wait.called)

    def test_silent_queue_observes_cancellation(self):
        cancel = Event()
        timer = Timer(0.05, cancel.set)
        timer.start()
        self.addCleanup(timer.join)
        with self.assertRaises(se.StageInterrupted):
            se._next_line(Queue(), time.monotonic() + 2, "fixture", cancel)

    def test_native_call_exception_never_falls_back_to_stdio(self):
        self.enterContext(patch.object(se, "run_workbuddy_gateway_stage", side_effect=se.WorkbuddyGatewayError("fixture")))
        self.enterContext(patch.object(native, "available", return_value=True))
        self.enterContext(patch.object(native, "run_workbuddy_native_stage", side_effect=OSError("ledger offline")))
        fallback = self.enterContext(patch.object(se, "run_workbuddy_acp_stage", return_value={"ok": True}))
        result = se.run_workbuddy_stage(self.root, {}, None)
        self.assertTrue(result.get("result_unknown"))
        fallback.assert_not_called()

    def test_web_stage_runs_using_real_controller(self):
        desktop = Path(__file__).resolve().parents[1] / "桌面程序"
        with patch.object(sys, "path", [str(desktop), *sys.path]):
            from web_shell import WebStageRunJob
        self.controller.create_goal("goal", "fixture", [dict(stage_id="s", executor="codex", model="fixture")])
        payloads = []
        job = WebStageRunJob(self.root, "goal", "s")
        job.completed.connect(lambda payload: payloads.append(json.loads(payload)))
        with patch("dispatch_policy.evaluate_dispatch", return_value={"allow": True}), \
                patch.object(se, "run_codex_stage", return_value={"ok": True, "output": "done"}) as runner:
            job.run()
        self.assertTrue(payloads[0]["ok"], payloads)
        runner.assert_called_once()
        self.assertEqual(self.controller.get_goal("goal")["stages"][0]["state"], "submitted")


if __name__ == "__main__":
    unittest.main()
