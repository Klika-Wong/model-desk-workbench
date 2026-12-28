"""Discovery, isolation, idempotency and turn-boundary regression checks."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import opencode_bridge as bridge
from project_connector import Exchange, ConnectorError


class Native:
    def __init__(self, project):
        self.item = dict(id="ses_example", location=dict(directory=str(project)),
                         title="Original", model=dict(providerID="provider", id="model-a"),
                         time=dict(created=1, updated=2), credentialID="DO_NOT_EXPORT")
        self.listed = [self.item]
        self.active = {"ses_example": dict(type="running")}
        self.inbox = {}
        self.messages = []
        self.calls = []
        self.timeout = False

    def __call__(self, method, path, project, body=None):
        self.calls.append((method, path, body))
        if path == "/api/session/active":
            if self.active is None:
                raise RuntimeError("offline")
            return dict(data=self.active)
        if path.startswith("/api/session?"):
            return dict(data=self.listed, cursor=dict(next="next-page"))
        if path.endswith("/inbox"):
            return dict(data=list(self.inbox.values()))
        if "/message?" in path:
            return dict(data=self.messages, cursor=dict(next=None))
        if method == "post":
            value = self.inbox.setdefault(body["id"], dict(
                id=body["id"], sessionID=self.item["id"], payload=body, type="user"))
            if self.timeout:
                raise subprocess.TimeoutExpired("opencode api", 30)
            return dict(data=value)
        return dict(data=self.item)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name).resolve()
        self.native = Native(self.project)
        self.exchange = Exchange(self.project)

    def send(self, **kwargs):
        return bridge.request(self.exchange, "codex", "prompt", session="ses_example",
                              prompt="Continue the task", request_id="turn-1", api=self.native, **kwargs)

    def test_discovery_survives_provider_key_and_model_change(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "first-test-only"}):
            before = bridge.discover(self.project, api=self.native)
        self.native.item["model"] = dict(providerID="other", id="new-model", variant="low")
        with patch.dict(os.environ, {"OPENAI_API_KEY": "rotated-test-only"}):
            after = bridge.discover(self.project, api=self.native)
        self.assertEqual(before["sessions"][0]["session"], after["sessions"][0]["session"])
        self.assertEqual(after["sessions"][0]["model"]["id"], "new-model")
        self.assertFalse(after["provider_key_required"])
        self.assertNotIn("DO_NOT_EXPORT", json.dumps(after))

    def test_cursor_cannot_leak_foreign_archived_or_child_sessions(self):
        self.native.listed += [
            dict(self.native.item, id="ses_foreign", location=dict(directory=str(self.project / "other"))),
            dict(self.native.item, id="ses_archived", time=dict(archived=10)),
            dict(self.native.item, id="ses_child", parentID="ses_parent")]
        result = bridge.discover(self.project, cursor="foreign-filter", api=self.native)
        self.assertEqual([row["session"] for row in result["sessions"]], ["ses_example"])
        self.assertEqual(result["next_cursor"], "next-page")

    def test_activity_failure_is_unknown_not_idle(self):
        self.native.active = None
        result = bridge.discover(self.project, api=self.native)
        self.assertEqual(result["sessions"][0]["activity"], "unknown")

    def test_foreign_session_refused_before_read_or_post(self):
        self.native.item["location"]["directory"] = str(self.project / "other")
        with self.assertRaises(ValueError):
            self.send()
        with self.assertRaises(ValueError):
            bridge.state(self.project, "ses_example", message_id="msg_example", api=self.native)
        self.assertTrue(all(c[1] == "/api/session/ses_example" for c in self.native.calls))

    def test_worktree_scope_is_not_owner_scope(self):
        with self.assertRaises(ValueError):
            self.send(execution_dir=self.project / "worktree")

    def test_invalid_session_cannot_inject_path(self):
        with self.assertRaises(ValueError):
            bridge.state(self.project, "ses_example/../other", api=self.native)
        self.assertEqual(self.native.calls, [])

    def test_duplicate_send_retains_id_across_key_rotation(self):
        first = self.send()
        self.native.item["model"]["id"] = "new-model"
        with patch.dict(os.environ, {"OPENAI_API_KEY": "rotated-test-only"}):
            second = self.send()
        self.assertEqual(first["message_id"], second["message_id"])
        self.assertEqual(len(self.native.inbox), 1)
        body = next(iter(self.native.inbox.values()))["payload"]
        self.assertEqual(body["delivery"], "queue")
        self.assertNotIn("model", body)
        self.assertNotIn("permissions", body)

    def test_timeout_is_not_replayed_and_state_finds_queued_message(self):
        self.native.timeout = True
        sent = self.send()
        self.assertEqual(sent["status"], "unknown")
        self.assertEqual(sum(c[0] == "post" for c in self.native.calls), 1)
        result = bridge.state(self.project, sent["session"], message_id=sent["message_id"], api=self.native)
        self.assertEqual(result["status"], "queued")

    def test_task_handoff_is_a_shared_pointer_not_private_transcript(self):
        (self.project / "file.txt").write_text("source", encoding="utf8")
        task = self.exchange.enqueue("Repair", "Fix", ["file.txt"], ["Pass"])
        self.exchange.task_handoff(task["id"], "Shared latest decision", 0, "codex")
        self.send(task_id=task["id"])
        body = next(iter(self.native.inbox.values()))["payload"]
        self.assertEqual(body["metadata"]["workbench_task"], task["id"])
        self.assertIn('"handoff_revision": 1', body["text"])
        self.assertIn("workbench_task_handoff", body["text"])
        self.assertEqual(self.exchange.get(task["id"])["state"], "queued")
        with self.assertRaises(ConnectorError):
            self.send(task_id="nonexistent")

    def test_sends_need_client_request_id_and_unarchived_session(self):
        with self.assertRaises(ValueError):
            bridge.request(self.exchange, None, "prompt", api=self.native)
        with self.assertRaises(ValueError):
            bridge.send(self.project, "ses_example", "hello", "", client="codex", api=self.native)
        self.native.item["time"]["archived"] = 10
        with self.assertRaises(ValueError):
            self.send()
        self.assertFalse(any(c[0] == "post" for c in self.native.calls))

    def test_reply_is_correlated_and_excludes_reasoning_tools_and_later_turn(self):
        self.native.messages = [
            dict(id="msg_newanswer", type="assistant", content=[dict(type="text", text="Unrelated")]),
            dict(id="msg_new", type="user", text="other"),
            dict(id="msg_idle", type="idle", outcome="succeeded"),
            dict(id="msg_answer", type="assistant", content=[
                dict(type="reasoning", text="DO_NOT_EXPORT"),
                dict(type="tool", output="DO_NOT_EXPORT"),
                dict(type="text", text="Public answer")]),
            dict(id="msg_request", type="user", text="request")]
        result = bridge.state(self.project, "ses_example", message_id="msg_request", api=self.native)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["reply"], "Public answer")
        self.assertNotIn("DO_NOT_EXPORT", json.dumps(result))

    def test_failed_turn_only_exposes_safe_diagnostic(self):
        for error, code in [
            (dict(type="provider_quota", response={"body": "DO_NOT_EXPORT"}), "insufficient_quota"),
            (dict(response={"status": 429, "body": '{"error":{"code":"insufficient_quota"}}'}), "insufficient_quota"),
            (dict(response={"status": 429}), "rate_limit"),
            (dict(response={"status": 401}), "authentication"),
            (dict(response={"status": 403}), "access_denied"),
            (dict(response={"status": 503}), "provider_unavailable"),
            (dict(type="provider_network"), "provider_network"),
            (dict(type="unknown", message="DO_NOT_EXPORT"), "unknown"),
            (None, "unknown"),
        ]:
            with self.subTest(code=code):
                self.native.messages = [
                    dict(type="idle", outcome="failed", error=dict(type="provider_quota")),
                    dict(type="user", id="msg_other"),
                    dict(type="idle", outcome="failed", error=error),
                    dict(type="assistant", model=dict(id="old", variant="high", secret="DO_NOT_EXPORT")),
                    dict(type="user", id="msg_request")]
                result = bridge.state(self.project, "ses_example", message_id="msg_request", api=self.native)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["failure"]["code"], code)
                self.assertEqual(result["turn_model"], {"id": "old", "variant": "high"})
                self.assertNotIn("DO_NOT_EXPORT", json.dumps(result))
                self.assertFalse(any(c[0] == "post" for c in self.native.calls))

    def test_assistant_error_only_used_for_terminal_failure(self):
        self.native.messages = [
            dict(type="idle", outcome="failed"),
            dict(type="assistant", error={"type": "provider_quota"}),
            dict(type="user", id="msg_request")]
        result = bridge.state(self.project, "ses_example", message_id="msg_request", api=self.native)
        self.assertEqual(result["failure"]["code"], "insufficient_quota")
        self.native.messages[0]["outcome"] = "succeeded"
        self.assertNotIn("failure", bridge.state(self.project, "ses_example",
                                                message_id="msg_request", api=self.native))

    def test_interleaved_user_turn_is_not_reported_as_our_success(self):
        self.native.messages = [
            dict(id="msg_idle", type="idle", outcome="succeeded"),
            dict(id="msg_answer", type="assistant", content=[dict(type="text", text="Other turn")]),
            dict(id="msg_other", type="user", text="interleaved"),
            dict(id="msg_request", type="user", text="request")]
        result = bridge.state(self.project, "ses_example", message_id="msg_request", api=self.native)
        self.assertEqual(result["status"], "superseded")
        self.assertEqual(result["reply"], "")

    def test_missing_message_is_unknown_and_does_not_send(self):
        result = bridge.state(self.project, "ses_example", message_id="msg_missing", api=self.native)
        self.assertEqual(result["status"], "unknown")
        self.assertFalse(any(c[0] == "post" for c in self.native.calls))

    def test_readonly_state_does_not_fetch_transcripts(self):
        result = bridge.state(self.project, "ses_example", api=self.native)
        self.assertNotIn("reply", result)
        self.assertEqual(len(self.native.calls), 2)

    def test_cli_transport_preserves_unicode_and_uses_existing_service(self):
        completed = subprocess.CompletedProcess([], 0, '{"data":{}}', "")
        with patch.object(bridge, "resolve_opencode_cli", return_value="opencode.exe"), \
                patch.object(bridge.subprocess, "run", return_value=completed) as run:
            bridge.native_api("post", "/api/session/ses_example/prompt", self.project, {"text": "继续任务"})
        args = run.call_args.args[0]
        self.assertEqual(json.loads(args[-1]), {"text": "继续任务"})
        self.assertNotIn("--standalone", args)
        self.assertNotIn("--server", args)
        self.assertNotIn("shell", run.call_args.kwargs)


@unittest.skipUnless(os.environ.get("RUN_OPENCODE_BRIDGE_LIVE") == "1",
                     "Requires the local OpenCode V2 service; no model calls.")
class LiveBridgeTests(unittest.TestCase):
    def test_codex_stdio_finds_new_sessions_and_native_queue_deduplicates(self):
        """Real Codex MCP config shape, CLI auth, Unicode and native inbox protocol."""
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp).resolve()
            script = Path(__file__).with_name("project_connector.py")
            sessions = []

            def create():
                item = bridge.native_api("post", "/api/session", project,
                                         dict(title="Workbench bridge transport test",
                                              location=dict(directory=str(project))))["data"]
                sessions.append(item["id"])
                return item["id"]

            async def scenario():
                params = StdioServerParameters(command=sys.executable,
                    args=[str(script), "--project", str(project), "serve", "--agent", "codex"],
                    env={**os.environ, "PYTHONUTF8": "1"})
                async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
                    await client.initialize()

                    async def call(name, args):
                        result = await client.call_tool(name, args)
                        self.assertFalse(result.isError, result.content)
                        return result.structuredContent or json.loads(result.content[0].text)

                    connection = await call("workbench_connection", {})
                    self.assertEqual(connection["memory_client"], "codex")
                    self.assertEqual(connection["opencode_discovery"], "workbench_opencode")
                    first = create()
                    listed = await call("workbench_opencode", {"action": "list"})
                    self.assertIn(first, [row["session"] for row in listed["sessions"]])
                    second = create()
                    listed = await call("workbench_opencode", {"action": "list"})
                    self.assertIn(second, [row["session"] for row in listed["sessions"]])
                    with patch.dict(os.environ, {"OPENAI_API_KEY": "test-rotation-no-model-call"}):
                        rotated = bridge.discover(project)
                    self.assertEqual({row["session"] for row in rotated["sessions"]}, {first, second})
                    ident = bridge._message_id(project, first, "codex", "transport-test")
                    body = dict(id=ident, text="中文传输验收，不启动模型。", delivery="queue", resume=False)
                    for _ in range(2):
                        receipt = bridge.native_api("post", "/api/session/" + first + "/prompt", project, body)
                        self.assertEqual(receipt["data"]["id"], ident)
                    inbox = bridge.native_api("get", "/api/session/" + first + "/inbox", project)["data"]
                    self.assertEqual(sum(item["id"] == ident for item in inbox), 1)
                    queued = await call("workbench_opencode",
                                        dict(action="state", session=first, message_id=ident))
                    self.assertEqual(queued["status"], "queued")
                    other = project / "other"
                    other.mkdir()
                    bridge.native_api("post", "/api/session/" + second + "/move", project,
                                      dict(directory=str(other)))
                    listed = await call("workbench_opencode", {"action": "list"})
                    self.assertNotIn(second, [row["session"] for row in listed["sessions"]])
                    refused = await client.call_tool("workbench_opencode",
                                                     dict(action="state", session=second))
                    self.assertTrue(refused.isError)

            try:
                asyncio.run(scenario())
            finally:
                for session in sessions:
                    bridge.native_api("delete", "/api/session/" + session, project)


if __name__ == "__main__":
    unittest.main()
