"""Offline ACP cancellation through both production WorkBuddy entry points."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import patch
from uuid import uuid4

import stage_executors as stages
from v6_runner import StreamingExecutor


class GatewayCancellationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)
        self.cancel = Event()
        self.blocked = Event()
        self.visible = Event()
        self.two_prompts = Event()
        self.release = Event()
        self.fail_method = None
        self.hold_cleanup = False
        self.hold = "session/prompt"
        self.methods = []
        self.stopped = []
        self.closed = []
        self.chunks = []
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def respond(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.respond(dict(busy=False))

            def do_DELETE(self):
                fixture.closed.append(self.headers.get("acp-connection-id"))
                self.control_reply()

            def control_reply(self):
                if fixture.hold_cleanup:
                    fixture.release.wait(6)
                try:
                    self.respond({})
                except OSError:
                    pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path.endswith("/connect"):
                    self.respond(dict(connectionId=uuid4().hex, sessionToken=uuid4().hex))
                    return
                method = payload["method"]
                cid = self.headers["acp-connection-id"]
                fixture.methods.append((cid, method))
                if method == fixture.fail_method:
                    fixture.release.wait(.25)
                    self.respond(dict(id=payload["id"], error={"message": "fixture failure"}))
                    return
                if method == "session/cancel":
                    fixture.stopped.append((cid, payload["params"]["sessionId"]))
                    self.control_reply()
                    return
                result = dict(sessionId=cid) if method == "session/new" else {}
                if method == "session/prompt":
                    result = dict(stopReason="end_turn")
                reply = dict(id=payload["id"], result=result)
                if method == "session/prompt":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    update = dict(method="session/update", params=dict(update=dict(
                        sessionUpdate="agent_message_chunk", content=dict(type="text", text="first"))))
                    self.wfile.write(b"data: " + json.dumps(update).encode() + b"\n\ndata: ")
                    self.wfile.flush()
                    if sum(method == "session/prompt" for _, method in fixture.methods) == 2:
                        fixture.two_prompts.set()
                if method == fixture.hold:
                    fixture.blocked.set()
                    fixture.release.wait(6)
                try:
                    if method == "session/prompt":
                        self.wfile.write(json.dumps(reply).encode() + b"\n\n")
                    else:
                        self.respond(reply)
                except OSError:
                    pass  # Client cancelled the active request.

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .02})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.addCleanup(self.release.set)
        url = "http://127.0.0.1:" + str(server.server_port)
        discover = patch.object(stages, "discover_gateway", return_value=(url, uuid4().hex))
        discover.start()
        self.addCleanup(discover.stop)
        self.selection = dict(host="workbuddy", model="fixture", effort="high")

    def v6(self):
        def emit(stream, data):
            self.chunks.append((stream, data))
            if stream == "stdout":
                self.visible.set()
        return StreamingExecutor()(self.selection, self.project, "offline fixture", emit, self.cancel)

    def legacy(self):
        stage = dict(self.selection, goal_id="goal", stage_id="s1", prompt="offline fixture")
        return stages.run_workbuddy_stage(self.project, stage, None, cancel_event=self.cancel)

    def exercise(self, run, *, legacy=False):
        with ThreadPoolExecutor() as pool:
            future = pool.submit(run)
            try:
                self.assertTrue(self.blocked.wait(4))
                if not legacy and self.hold == "session/prompt":
                    self.assertTrue(self.visible.wait(2))
                self.cancel.set()
                if legacy:
                    with self.assertRaises(stages.StageInterrupted):
                        future.result(timeout=1.5)
                else:
                    result = future.result(timeout=1.5)
                    self.assertFalse(result["ok"])
                    self.assertTrue(result["cancelled"])
                    self.assertEqual(bool(result.get("result_unknown")), self.hold == "session/prompt")
                prompts = [cid for cid, method in self.methods if method == "session/prompt"]
                self.assertEqual(len(prompts), int(self.hold == "session/prompt"))
                self.assertEqual(self.stopped, [(cid, cid) for cid in prompts])
                self.assertEqual(len(self.closed), 1)
                if prompts:
                    self.assertEqual(self.closed, prompts)
            finally:
                self.release.set()

    def test_failed_handshake_is_closed_before_one_fallback(self):
        self.fail_method = "initialize"
        closed_at_dispatch = []

        def stdio(*args, **kwargs):
            closed_at_dispatch.extend(self.closed)
            return dict(ok=True, output="offline answer")

        with patch("workbuddy_native_stage.available", return_value=False), \
             patch.object(stages, "run_workbuddy_acp_stage", side_effect=stdio) as run:
            result = self.v6()
        self.assertTrue(result["ok"])
        run.assert_called_once()
        self.assertEqual(run.call_args.args[1]["prompt"], "offline fixture")
        self.assertEqual([m for _, m in self.methods], ["initialize"])
        self.assertEqual(closed_at_dispatch, [self.methods[0][0]])
        self.assertEqual(self.closed, closed_at_dispatch)

    def test_refused_model_configuration_stops_before_prompt(self):
        self.fail_method = "session/set_config_option"
        with patch.object(stages, "run_workbuddy_fallback") as fallback:
            result = self.v6()
        self.assertFalse(result["ok"])
        fallback.assert_not_called()
        self.assertEqual(sum(m == "initialize" for _, m in self.methods), 1)
        self.assertFalse(any(m == "session/prompt" for _, m in self.methods))

    def test_gateway_error_after_prompt_does_not_dispatch_again(self):
        self.fail_method = "session/prompt"
        with patch("workbuddy_native_stage.available") as native, \
             patch.object(stages, "run_workbuddy_acp_stage") as stdio:
            result = self.v6()
        self.assertFalse(result["ok"])
        self.assertTrue(result["result_unknown"])
        self.assertEqual(sum(m == "session/prompt" for _, m in self.methods), 1)
        native.assert_not_called()
        stdio.assert_not_called()

    def test_v6_cancel_during_silent_partial_sse_line(self):
        with patch.object(stages, "run_workbuddy_fallback", side_effect=AssertionError("unexpected fallback")):
            self.exercise(self.v6)
        self.assertIn(("stdout", "first"), self.chunks)

    def test_legacy_cancel_during_silent_partial_sse_line(self):
        with patch.object(stages, "run_workbuddy_acp_stage", side_effect=AssertionError("unexpected fallback")):
            self.exercise(self.legacy, legacy=True)

    def test_v6_cancel_while_waiting_for_session_headers(self):
        self.hold = "session/new"
        with patch.object(stages, "run_workbuddy_fallback", side_effect=AssertionError("unexpected fallback")):
            self.exercise(self.v6)

    def test_normal_stream_after_a_quiet_interval(self):
        with ThreadPoolExecutor() as pool:
            future = pool.submit(self.v6)
            try:
                self.assertTrue(self.blocked.wait(4))
                self.assertFalse(self.release.wait(.3))
            finally:
                self.release.set()
            result = future.result(timeout=3)
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "first")
        self.assertFalse(self.stopped)

    def test_unresponsive_cancel_and_delete_are_bounded(self):
        self.hold_cleanup = True
        self.exercise(self.v6)

    def test_cancel_endpoint_stops_worker_and_records_one_interruption(self):
        from v6_server import WorkbenchService
        app = WorkbenchService(self.project, hosts_override={"workbuddy": True})
        try:
            manager = app.context()["runs"]
            manager.store.upsert_model(dict(host="workbuddy", model="fixture", default_effort="high", enabled=True))
            run = manager.create(dict(stages=[dict(self.selection, prompt="offline fixture")],
                                      isolate_worktree=False))
            rid = run["run_id"]
            self.assertTrue(self.blocked.wait(4))
            app.dispatch("POST", "runs/" + rid + "/cancel", {}, dict(expected_project=str(self.project)))
            final = manager.wait(rid, timeout=3)
            self.assertEqual((final["state"], final["stages"][0]["state"]), ("cancelled", "cancelled"))
            calls = manager.store.ledger.export()["calls"]
            self.assertEqual([call["result"]["outcome"] for call in calls], ["interrupted"])
            self.assertEqual(sum(method == "session/prompt" for _, method in self.methods), 1)
            self.assertEqual(len(self.stopped), 1)
        finally:
            self.release.set()
            app.shutdown()

    def test_cancel_only_its_own_concurrent_session(self):
        with ThreadPoolExecutor() as pool:
            first = pool.submit(self.v6)
            try:
                self.assertTrue(self.blocked.wait(4))
                second = pool.submit(StreamingExecutor(), self.selection, self.project, "second fixture",
                                     lambda *_: None, Event())
                self.assertTrue(self.two_prompts.wait(4))
                a, b = [cid for cid, method in self.methods if method == "session/prompt"]
                self.assertNotEqual(a, b)
                self.cancel.set()
                self.assertTrue(first.result(timeout=1.5)["cancelled"])
                self.assertFalse(second.done())
                self.assertEqual(self.stopped, [(a, a)])
                self.assertEqual(self.closed, [a])
            finally:
                self.release.set()
            self.assertTrue(second.result(timeout=2)["ok"])
            self.assertEqual(self.closed, [a, b])
