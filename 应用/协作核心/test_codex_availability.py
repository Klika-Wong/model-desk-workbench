"""No live CLI, desktop history, model request or user configuration."""
import json
from pathlib import Path
from queue import Queue
import tempfile
import threading
from unittest import TestCase
from unittest.mock import Mock, patch

import codex_retry as retry
import codex_warm
import v6_runner
from pool_router import route_with_failover
from test_codex_warm import Pipe, SID


ERROR = dict(code="model_not_in_accessible_catalog", message="synthetic-private-value")
MODEL = "selected-model"


class CodexAvailability(TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name).resolve()
        self.catalog = dict(data=[dict(model=MODEL, hidden=False)])
        codex_warm.shutdown()
        self.addCleanup(codex_warm.shutdown)

    def test_catalog_and_desktop_are_not_proof_of_cli_access(self):
        desktop = dict(source="desktop", model=MODEL, invocation="succeeded")
        result = retry.diagnostic(MODEL, self.catalog, desktop)
        self.assertTrue(result["catalog_visible"])
        self.assertEqual(result["invocation"], "untested")
        self.assertIsNone(retry.diagnostic(MODEL, dict(data=[], nextCursor="more"))["catalog_visible"])
        self.assertIsNone(retry.diagnostic(MODEL, dict(data=[], nextCursor=False))["catalog_visible"])
        self.assertFalse(retry.diagnostic(MODEL, dict(data=[]))["catalog_visible"])
        other = dict(source="codex-cli", model="other", invocation="succeeded")
        self.assertEqual(retry.diagnostic(MODEL, self.catalog, other)["invocation"], "untested")

    def drive(self, *frames, resume_id=""):
        events = Queue()
        for frame in frames:
            events.put(frame if isinstance(frame, tuple) else ("stdout", json.dumps(frame)))
        events.put(("stdout", None))
        events.put(("stderr", None))
        proc = Mock()
        proc.wait.return_value = 0
        emit = Mock()
        with patch("workbench_health.guard_codex"), patch("codex_cli.executable", return_value="stub"), \
             patch("stage_executors._opencode_proxy_env", return_value={}), \
             patch.object(v6_runner, "_spawn", return_value=proc) as spawn, \
             patch.object(v6_runner, "_readers", return_value=(events, [])), \
             patch.object(v6_runner, "kill_process_tree") as close:
            result = v6_runner.StreamingExecutor()(dict(host="codex", model=MODEL, effort="medium"),
                    self.root, "synthetic request", emit, threading.Event(), prepared_context=True, resume_id=resume_id)
        spawn.assert_called_once()
        cmd = spawn.call_args.args[0]
        self.assertEqual(cmd[cmd.index("-m")+1], MODEL)
        close.assert_called_once()
        self.assertNotIn("synthetic-private-value", str((result, emit.mock_calls)))
        return result

    def test_rejection_before_more_output_stops_stream_without_fabricating_success(self):
        for error in (dict(type="turn.failed", error=ERROR), dict(type="error", message=json.dumps(ERROR)),
                      ("stderr", "ERROR " + json.dumps(ERROR))):
            result = self.drive(dict(type="thread.started", thread_id=SID), error,
                                dict(type="item.completed", item=dict(type="agent_message", text="late")),
                                dict(type="turn.completed"))
            self.assertFalse(result["ok"])
            self.assertFalse(result["retryable"])
            self.assertEqual(result["output"], "")
            summary = retry.diagnostic(MODEL, self.catalog, result["cli_status"])
            self.assertEqual((summary["catalog_visible"], summary["invocation"]), (True, "rejected"))

    def test_resume_stderr_rejection_subtracts_prior_usage(self):
        with patch.object(v6_runner, "codex_usage_before_resume", return_value=dict(input_tokens=100, output_tokens=20)):
            result = self.drive(dict(type="thread.started", thread_id=SID),
                                dict(type="turn.completed", usage=dict(input_tokens=115, output_tokens=27)),
                                ("stderr", "ERROR " + json.dumps(ERROR)), resume_id=SID)
        self.assertEqual(result["cli_status"]["invocation"], "rejected")
        self.assertEqual((result["usage"]["input_tokens"], result["usage"]["output_tokens"]), (15, 7))

    def test_normal_output_mentioning_error_code_remains_an_answer(self):
        result = self.drive(dict(type="thread.started", thread_id=SID),
                            dict(type="item.completed", item=dict(type="agent_message", text=ERROR["code"])),
                            dict(type="turn.completed"))
        self.assertEqual(result["output"], ERROR["code"])
        self.assertEqual(result["cli_status"]["invocation"], "succeeded")
        self.assertEqual(self.drive(dict(type="turn.completed"))["cli_status"]["invocation"], "unknown")

    def test_nested_or_conflicting_receipt_cannot_keep_a_previous_answer(self):
        for error in ({"details": ERROR}, {"details": [ERROR]}, {"code": "OTHER", "data": {
                "body": json.dumps({"error": ERROR})}}):
            for kind in ("turn.failed", "error", "turn.completed"):
                result = self.drive(dict(type="thread.started", thread_id=SID),
                                    dict(type="item.completed", item=dict(type="agent_message", text="fragment")),
                                    dict(type=kind, error=error, usage={"input_tokens": 17}))
                self.assertFalse(result["ok"])
                self.assertFalse(result["retryable"])
                self.assertEqual(result["output"], "")
                self.assertEqual(result["cli_status"]["invocation"], "rejected")
                if kind == "turn.completed":
                    self.assertEqual(result["usage"]["input_tokens"], 17)

    def test_unknown_completion_error_never_becomes_a_success(self):
        result = self.drive(dict(type="thread.started", thread_id=SID),
                            dict(type="item.completed", item=dict(type="agent_message", text="fragment")),
                            dict(type="turn.completed", error={"message": ERROR["message"]}))
        self.assertFalse(result["ok"])
        self.assertTrue(result["result_unknown"])
        self.assertEqual(result["cli_status"]["invocation"], "unknown")
        self.assertFalse(result["output"])

    def test_debug_diagnostics_are_distinct_from_stderr_errors(self):
        for message in ("DEBUG query mentions " + ERROR["code"], "INFO " + ERROR["code"],
                        json.dumps({"level": "DEBUG", "message": ERROR["code"]})):
            out = self.drive(dict(type="thread.started", thread_id=SID), ("stderr", message),
                             dict(type="item.completed", item=dict(type="agent_message", text="answer")),
                             dict(type="turn.completed"))
            self.assertEqual(out["cli_status"]["invocation"], "succeeded")
        for message in ("ERROR: " + json.dumps(ERROR), "2026-10-01T12:00:00Z ERROR " + ERROR["code"],
                        json.dumps({"level": "ERROR", "error": ERROR})):
            self.assertEqual(self.drive(("stderr", message))["cli_status"]["invocation"], "rejected")

    def test_declared_rejection_never_triggers_quota_failover(self):
        execute = Mock(return_value=retry.rejected(MODEL))
        pool = Mock()
        pool.list_ordered_candidates.return_value = [
            dict(id="1", native_model=MODEL, host="codex"), dict(id="2", native_model="other", host="codex")]
        result = route_with_failover(self.root, host="codex", model=MODEL, allow_failover=True,
                                     gate=lambda *a, **kw: dict(allow=True), execute=execute, pool=pool)
        execute.assert_called_once()
        self.assertFalse(result["ok"])
        self.assertEqual(result["applied_config"]["model"], MODEL)

    def test_warm_rejection_never_returns_to_cli_or_idle_slot(self):
        for failing in ("thread/start", "turn/start", "error", "turn/completed"):
            class RejectPipe(Pipe):
                def write(self, msg):
                    request = json.loads(msg)
                    if request.get("method") == failing:
                        self.push(dict(id=request["id"], error=ERROR))
                        return
                    super().write(msg)
                    if request.get("method") == "turn/start":
                        if failing == "error":
                            self.push(dict(method="error", params=dict(threadId=SID, turnId="1", error=ERROR,
                                                                        willRetry=True)))
                        elif failing == "turn/completed":
                            self.push(dict(method=failing, params=dict(threadId=SID, turn=dict(id="1",
                                                                         status="failed", error=ERROR))))
            pipe = RejectPipe()
            pipe.mode = "timeout"
            emit = Mock()
            with patch.object(v6_runner, "_spawn", return_value=pipe) as spawn, \
                 patch.object(v6_runner, "_readers", return_value=(pipe.events, [])), \
                 patch.object(codex_warm, "_scope", return_value=b"fixture"), \
                 patch.object(v6_runner, "kill_process_tree") as close:
                result = codex_warm.chat("stub", self.root, {}, "", MODEL, "medium", "", "synthetic", emit,
                                          threading.Event(), Mock(), Mock(), None, None)
            spawn.assert_called_once()
            close.assert_called_once()
            self.assertIsNone(codex_warm._idle)
            self.assertEqual(result["cli_status"]["invocation"], "rejected")
            self.assertNotIn("synthetic-private-value", str((result, emit.mock_calls)))
