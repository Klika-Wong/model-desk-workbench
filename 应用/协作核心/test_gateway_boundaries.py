"""Offline boundary tests for Gateway fallback, prompt replay, busy blocking, and effort."""
from __future__ import annotations

import io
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
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

import model_strength_switch as mss  # noqa: E402
import stage_executors  # noqa: E402


def gateway_stage(**values):
    data = {
        "goal_id": "goal-gw", "stage_id": "s1", "model": "deepseek-v4-pro",
        "effort": "medium", "prompt": "hello gateway",
    }
    data.update(values)
    return data


class RecordingClient:
    """In-memory Gateway client; nothing here opens a socket."""

    last = None

    def __init__(self, base_url, password, **_kwargs):
        type(self).last = self
        self.base_url = base_url
        self.password = password
        self.chunks: list[str] = []
        self.calls: list = []
        self.connection_id = None
        self.session_token = None

    def wait_until_idle(self, timeout=15.0, *, deadline=None):
        self.calls.append("wait")

    def connect(self, timeout=10.0, *, deadline=None):
        self.calls.append("connect")

    def initialize(self, *, deadline=None):
        self.calls.append("initialize")

    def new_session(self, cwd, *, deadline=None):
        self.calls.append("new_session")
        return "session-test"

    def set_config(self, session_id, config_id, value, req_id, *, deadline=None):
        self.calls.append(("set_config", config_id, value))

    def prompt(self, session_id, text, timeout=180.0, *, deadline=None):
        self.calls.append("prompt")
        self.chunks.append("gateway answer")
        return {"stopReason": "end_turn"}

    def close(self):
        self.calls.append("close")
        self.connection_id = None


class ConnectFails(RecordingClient):
    def connect(self, timeout=10.0, *, deadline=None):
        self.calls.append("connect")
        raise OSError("connection refused by fixture")


class ConnectFailsEmpty(RecordingClient):
    def connect(self, timeout=10.0, *, deadline=None):
        self.calls.append("connect")
        raise TimeoutError()


class NewSessionFails(RecordingClient):
    def new_session(self, cwd, *, deadline=None):
        self.calls.append("new_session")
        raise RuntimeError("session/new failed: missing sessionId")


class PromptTimeout(RecordingClient):
    def prompt(self, session_id, text, timeout=180.0, *, deadline=None):
        self.calls.append("prompt")
        raise TimeoutError("SSE stream stalled after prompt")


class ThoughtLevelRejected(RecordingClient):
    def set_config(self, session_id, config_id, value, req_id, *, deadline=None):
        self.calls.append(("set_config", config_id, value))
        if config_id == "thought_level":
            raise RuntimeError("unsupported thought_level: host rejected request")


class SlowConnect(RecordingClient):
    def connect(self, timeout=10.0, *, deadline=None):
        self.calls.append("connect")
        time.sleep(0.12)


class FakeProcess:
    def __init__(self, lines):
        self.stdout = io.StringIO("\n".join(lines))
        self.stdin = io.StringIO()
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode

    def poll(self):
        return self.returncode

    def terminate(self):
        pass

    def kill(self):
        pass


class GatewayBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def _run_gateway(self, client_cls, **stage_values):
        with patch.object(stage_executors, "discover_gateway",
                          return_value=("http://127.0.0.1:9", "pw-mock")), \
                patch.object(stage_executors, "WorkbuddyGatewayAcp", client_cls):
            return stage_executors.run_workbuddy_gateway_stage(
                self.root, gateway_stage(**stage_values), None,
                gateway_port=9, password="pw-mock",
            )

    def test_connect_failure_before_prompt_falls_back_to_stdio(self):
        import workbuddy_native_stage
        fallback_result = {"ok": True, "output": "stdio answer", "error": "", "call_id": "fallback-call"}
        with patch.object(stage_executors, "discover_gateway",
                          return_value=("http://127.0.0.1:9", "pw-mock")), \
                patch.object(stage_executors, "WorkbuddyGatewayAcp", ConnectFails), \
                patch.object(workbuddy_native_stage, "available", return_value=False), \
                patch.object(stage_executors, "run_workbuddy_acp_stage",
                             return_value=dict(fallback_result)) as fallback:
            result = stage_executors.run_workbuddy_stage(
                self.root, gateway_stage(), None, gateway_port=9,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["transport"], "stdio_fallback")
        self.assertIn("connection refused", result["gateway_fallback_reason"])
        self.assertIn("[Gateway降级:", result["output"])
        fallback.assert_called_once()

    def test_connect_failure_before_prompt_falls_back_to_native_pipe(self):
        import workbuddy_native_stage
        native_result = {
            "ok": True, "output": "native pipe answer", "error": "",
            "call_id": "native-call", "transport": "native_pipe",
        }
        with patch.object(stage_executors, "discover_gateway",
                          return_value=("http://127.0.0.1:9", "pw-mock")), \
                patch.object(stage_executors, "WorkbuddyGatewayAcp", ConnectFails), \
                patch.object(workbuddy_native_stage, "available", return_value=True), \
                patch.object(workbuddy_native_stage, "run_workbuddy_native_stage",
                             return_value=dict(native_result)) as native_run, \
                patch.object(stage_executors, "run_workbuddy_acp_stage") as stdio_run:
            result = stage_executors.run_workbuddy_stage(
                self.root, gateway_stage(), None, gateway_port=9,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["transport"], "native_pipe")
        self.assertIn("connection refused", result["gateway_fallback_reason"])
        self.assertIn("[Gateway降级→原生管道:", result["output"])
        native_run.assert_called_once()
        stdio_run.assert_not_called()

    def test_new_session_failure_before_prompt_falls_back_to_stdio(self):
        import workbuddy_native_stage
        fallback_result = {"ok": True, "output": "stdio answer", "error": "", "call_id": "fallback-call"}
        with patch.object(stage_executors, "discover_gateway",
                          return_value=("http://127.0.0.1:9", "pw-mock")), \
                patch.object(stage_executors, "WorkbuddyGatewayAcp", NewSessionFails), \
                patch.object(workbuddy_native_stage, "available", return_value=False), \
                patch.object(stage_executors, "run_workbuddy_acp_stage",
                             return_value=dict(fallback_result)) as fallback:
            result = stage_executors.run_workbuddy_stage(
                self.root, gateway_stage(), None, gateway_port=9,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["transport"], "stdio_fallback")
        self.assertIn("new_session", result["gateway_fallback_reason"])
        self.assertIn("[Gateway降级:", result["output"])
        fallback.assert_called_once()

    def test_empty_exception_message_preserves_fallback_reason(self):
        import workbuddy_native_stage
        fallback_result = {"ok": True, "output": "stdio answer", "error": "", "call_id": "fallback-call"}
        with patch.object(stage_executors, "discover_gateway",
                          return_value=("http://127.0.0.1:9", "pw-mock")), \
                patch.object(stage_executors, "WorkbuddyGatewayAcp", ConnectFailsEmpty), \
                patch.object(workbuddy_native_stage, "available", return_value=False), \
                patch.object(stage_executors, "run_workbuddy_acp_stage",
                             return_value=dict(fallback_result)):
            result = stage_executors.run_workbuddy_stage(
                self.root, gateway_stage(), None, gateway_port=9,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["gateway_fallback_reason"], "TimeoutError")
        self.assertIn("[Gateway降级: TimeoutError]", result["output"])

    def test_successful_gateway_keeps_transport_and_effort_evidence(self):
        result = self._run_gateway(RecordingClient, effort="high")
        self.assertTrue(result["ok"])
        self.assertEqual(result["transport"], "gateway")
        self.assertEqual(result["gateway_fallback_reason"], "")
        self.assertTrue(result["prompt_sent"])
        self.assertEqual(result["requested_config"]["effort"], "high")
        self.assertEqual(result["applied_config"]["effort"], "high")
        self.assertEqual(result["applied_config"]["native_thought_level"], "high")

    def test_prompt_timeout_after_send_is_never_replayed(self):
        with patch.object(stage_executors, "discover_gateway",
                          return_value=("http://127.0.0.1:9", "pw-mock")), \
                patch.object(stage_executors, "WorkbuddyGatewayAcp", PromptTimeout), \
                patch.object(stage_executors, "run_workbuddy_acp_stage") as fallback:
            result = stage_executors.run_workbuddy_stage(
                self.root, gateway_stage(), None, gateway_port=9,
            )
        self.assertFalse(result["ok"])
        self.assertTrue(result["prompt_sent"])
        self.assertTrue(result["result_unknown"])
        self.assertEqual(result["transport"], "gateway")
        self.assertIn("TimeoutError", result["error"])
        fallback.assert_not_called()

    def test_direct_gateway_skips_unused_opener(self):
        with patch.object(stage_executors.urllib.request, "build_opener") as build:
            direct = stage_executors.WorkbuddyGatewayAcp("http://127.0.0.1:9", "fixture")
            self.assertTrue(direct._local_http)
            build.assert_not_called()
            secure = stage_executors.WorkbuddyGatewayAcp("https://example.invalid", "fixture")
            self.assertIs(secure.opener, build.return_value)
            build.assert_called_once()

    def test_busy_gateway_blocks_before_prompt(self):
        with patch.object(stage_executors, "discover_gateway",
                          return_value=("http://127.0.0.1:9", "pw-mock")), \
                patch.object(stage_executors.WorkbuddyGatewayAcp, "status",
                             return_value={"busy": True}), \
                patch.object(stage_executors.WorkbuddyGatewayAcp, "prompt") as prompt:
            with self.assertRaises(stage_executors.WorkbuddyGatewayError) as caught:
                stage_executors.run_workbuddy_gateway_stage(
                    self.root, gateway_stage(), None, timeout=0.05,
                    gateway_port=9, password="pw-mock",
                )
        self.assertIn("忙", str(caught.exception))
        prompt.assert_not_called()

    def test_status_read_error_blocks_before_connect_and_prompt(self):
        with patch.object(stage_executors, "discover_gateway",
                          return_value=("http://127.0.0.1:9", "pw-mock")), \
                patch.object(stage_executors.WorkbuddyGatewayAcp, "status",
                             side_effect=OSError("status socket closed")), \
                patch.object(stage_executors.WorkbuddyGatewayAcp, "connect") as connect, \
                patch.object(stage_executors.WorkbuddyGatewayAcp, "prompt") as prompt:
            with self.assertRaises(stage_executors.WorkbuddyGatewayError) as caught:
                stage_executors.run_workbuddy_gateway_stage(
                    self.root, gateway_stage(), None, timeout=0.05,
                    gateway_port=9, password="pw-mock",
                )
        self.assertIn("状态不可读", str(caught.exception))
        connect.assert_not_called()
        prompt.assert_not_called()

    def test_tool_executing_status_blocks_before_connect_and_prompt(self):
        with patch.object(stage_executors, "discover_gateway",
                          return_value=("http://127.0.0.1:9", "pw-mock")), \
                patch.object(stage_executors.WorkbuddyGatewayAcp, "status",
                             return_value={"busy": False, "runStatus": "tool_executing"}), \
                patch.object(stage_executors.WorkbuddyGatewayAcp, "connect") as connect, \
                patch.object(stage_executors.WorkbuddyGatewayAcp, "prompt") as prompt:
            with self.assertRaises(stage_executors.WorkbuddyGatewayError) as caught:
                stage_executors.run_workbuddy_gateway_stage(
                    self.root, gateway_stage(), None, timeout=0.05,
                    gateway_port=9, password="pw-mock",
                )
        self.assertIn("忙", str(caught.exception))
        connect.assert_not_called()
        prompt.assert_not_called()

    def test_total_deadline_covers_every_pre_prompt_step(self):
        with patch.object(stage_executors, "discover_gateway",
                          return_value=("http://127.0.0.1:9", "pw-mock")), \
                patch.object(stage_executors, "WorkbuddyGatewayAcp", SlowConnect), \
                patch.object(SlowConnect, "prompt") as prompt:
            started = time.monotonic()
            with self.assertRaises(TimeoutError):
                stage_executors.run_workbuddy_gateway_stage(
                    self.root, gateway_stage(), None, timeout=0.05,
                    gateway_port=9, password="pw-mock",
                )
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.0)
        prompt.assert_not_called()

    def test_gateway_thought_level_error_is_not_swallowed(self):
        result = self._run_gateway(ThoughtLevelRejected, effort="high")
        self.assertFalse(result["ok"])
        self.assertIn("thought_level", result["error"])
        self.assertEqual(result["requested_config"]["effort"], "high")
        self.assertIsNone(result["applied_config"]["effort"])
        self.assertNotIn("prompt", ThoughtLevelRejected.last.calls)

    def test_workbuddy_stdio_off_or_low_fails_explicitly_without_launch(self):
        home = self.root / "workbuddy"
        cli = home / "resources/app.asar.unpacked/cli/bin/codebuddy"
        cli.parent.mkdir(parents=True)
        cli.touch()
        (home / "WorkBuddy.exe").touch()
        profile = self.root / ".workbuddy"
        profile.mkdir()
        for effort in ("off", "low"):
            with self.subTest(effort=effort), \
                    patch.object(stage_executors, "TaskProcess") as popen:
                result = stage_executors.run_workbuddy_acp_stage(
                    self.root, gateway_stage(effort=effort), None,
                    wb_home=str(home), wb_profile=str(profile),
                )
            popen.assert_not_called()
            self.assertFalse(result["ok"])
            self.assertIn("thought_level", result["error"])
            self.assertEqual(result["requested_config"]["effort"], effort)
            self.assertIsNone(result["applied_config"]["effort"])

    def test_workbuddy_stdio_high_passes_thought_level_and_records_applied(self):
        home = self.root / "workbuddy"
        cli = home / "resources/app.asar.unpacked/cli/bin/codebuddy"
        cli.parent.mkdir(parents=True)
        cli.touch()
        (home / "WorkBuddy.exe").touch()
        profile = self.root / ".workbuddy"
        profile.mkdir()
        messages = [
            {"id": 1, "result": {}},
            {"id": 2, "result": {"sessionId": "test-only"}},
            {"id": 3, "result": {}},
            {"id": 4, "result": {}},
            {"method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "answer"},
            }}},
            {"id": 5, "result": {"stopReason": "end_turn"}},
        ]
        proc = FakeProcess([json.dumps(message) for message in messages])
        with patch.object(stage_executors, "TaskProcess", return_value=proc):
            result = stage_executors.run_workbuddy_acp_stage(
                self.root, gateway_stage(effort="high"), None,
                wb_home=str(home), wb_profile=str(profile),
            )
        written = proc.stdin.getvalue()
        self.assertIn('"thought_level"', written)
        self.assertIn('"high"', written)
        self.assertTrue(result["ok"])
        self.assertEqual(result["applied_config"]["native_thought_level"], "high")
        self.assertEqual(result["transport"], "stdio")

    def test_opencode_effort_is_forwarded_on_the_real_cli_arguments(self):
        proc = FakeProcess([json.dumps({"type": "text", "part": {"text": "opencode done"}})])
        with patch.object(stage_executors, "resolve_opencode_cli", return_value="opencode"), \
                patch.object(stage_executors, "TaskProcess", return_value=proc) as popen:
            result = stage_executors.run_opencode_stage(
                self.root, gateway_stage(model="opencode-go/deepseek-v4.1-flash", effort="high"), None,
            )
        command = popen.call_args.args[0]
        self.assertIn("opencode-go/deepseek-v4.1-flash#high", command)
        self.assertIn("--thinking", command)
        self.assertTrue(result["ok"])
        self.assertEqual(result["requested_config"]["effort"], "high")
        self.assertEqual(result["applied_config"]["effort"], "high")
        self.assertEqual(result["applied_config"]["cli_args"], ["-m", "opencode-go/deepseek-v4.1-flash#high", "--thinking"])

    def test_workbuddy_thought_level_helper_never_downgrades(self):
        self.assertEqual(mss.workbuddy_thought_level("high"), "high")
        self.assertEqual(mss.workbuddy_thought_level("xhigh"), "high")
        self.assertEqual(mss.workbuddy_thought_level("medium"), "enabled")
        for effort in ("off", "low"):
            with self.subTest(effort=effort), self.assertRaises(mss.StrengthSwitchError):
                mss.workbuddy_thought_level(effort)


if __name__ == "__main__":
    unittest.main()
