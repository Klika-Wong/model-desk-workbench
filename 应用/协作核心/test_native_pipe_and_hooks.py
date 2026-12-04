"""Tests for WorkBuddy native_pipe fallback wiring, tool_job whitelist, and extension_hooks."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extension_hooks
import stage_executors
import workbuddy_native_stage as wns


class NativePipeAndHooksTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        extension_hooks.clear_extensions()
        self.addCleanup(extension_hooks.clear_extensions)

    def test_stage_executor_uses_native_pipe_before_stdio_when_available(self):
        stage = {"goal_id": "g1", "stage_id": "s1", "model": "hy4flash-free", "effort": "medium", "prompt": "hi"}
        with patch.object(
            stage_executors,
            "run_workbuddy_gateway_stage",
            side_effect=stage_executors.WorkbuddyGatewayError("no gateway password"),
        ), patch.object(wns, "available", return_value=True) as avail_mock, patch.object(
            wns,
            "run_workbuddy_native_stage",
            return_value={"ok": True, "output": "NATIVE_OK", "error": "", "transport": "native_pipe", "usage": {}},
        ) as native_mock, patch.object(stage_executors, "run_workbuddy_acp_stage") as stdio_mock:
            res = stage_executors.run_workbuddy_stage(self.root, stage, None)

        avail_mock.assert_called_once()
        native_mock.assert_called_once()
        stdio_mock.assert_not_called()
        self.assertTrue(res["ok"])
        self.assertEqual(res["transport"], "native_pipe")
        self.assertIn("NATIVE_OK", res["output"])
        self.assertIn("Gateway降级→原生管道", res["output"])

    def test_native_stage_prepares_tool_job_only_when_whitelist_given(self):
        (self.root / "app.js").write_text("console.log(1);\n", encoding="utf-8")
        fake_client = MagicMock()
        fake_client.request.side_effect = [
            {"protocolVersion": 1},
            {"sessionId": "sid-1"},
            {},
            {},
            {"stopReason": "end_turn"},
        ]

        def fake_request(method, params, timeout=None, event=None):
            if method == "session/prompt" and event:
                event({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "DONE"}})
            return {"stopReason": "end_turn"} if method == "session/prompt" else {"sessionId": "sid-1", "protocolVersion": 1}

        fake_client.request.side_effect = fake_request

        with patch.object(wns.wb, "installation", return_value={"product_name": "WorkBuddy"}), patch.object(
            wns.host, "create_client", return_value=fake_client
        ) as create_mock:
            res = wns.run_workbuddy_native_stage(
                self.root,
                {"goal_id": "g", "stage_id": "s", "model": "hy4flash-free", "prompt": "edit"},
                None,
                writable=["app.js"],
            )
        self.assertTrue(res["ok"])
        tool_job = create_mock.call_args.kwargs["tool_job"]
        self.assertIsNotNone(tool_job)
        job_data = json.loads(Path(tool_job).read_text(encoding="utf-8"))
        self.assertEqual(job_data["files"], ["app.js"])

    def test_extension_hooks_registration_isolation_and_scoring(self):
        extension_hooks.register_route_scorer("prefer_local", lambda cands, ctx: sorted(cands, key=lambda c: c.get("host") != "local"))
        ordered = extension_hooks.score_candidates([{"host": "codex"}, {"host": "local"}])
        self.assertEqual(ordered[0]["host"], "local")

        def broken_hook(_payload):
            raise RuntimeError("boom")

        extension_hooks.register_event_hook("after_dispatch", "bad", broken_hook)
        extension_hooks.register_event_hook("after_dispatch", "good", lambda p: p.get("id"))
        ev_res = extension_hooks.emit_event("after_dispatch", {"id": "c1"})
        self.assertEqual(len(ev_res), 2)
        self.assertFalse(ev_res[0]["ok"])
        self.assertTrue(ev_res[1]["ok"])
        self.assertEqual(ev_res[1]["result"], "c1")


if __name__ == "__main__":
    unittest.main()
