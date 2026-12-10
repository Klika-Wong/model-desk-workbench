"""Exercise the ACP permission round trip and explicit model selection offline."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from antigravity_acp import AntigravityChat


def peer():
    def emit(**fields):
        print(json.dumps(dict(jsonrpc="2.0", **fields)), flush=True)
    for line in sys.stdin:
        msg = json.loads(line)
        method = msg.get("method")
        if method == "initialize":
            result = dict(protocolVersion=1, authMethods=[dict(id="oauth-personal")])
        elif method == "authenticate":
            assert msg["params"]["methodId"] == "oauth-personal"
            result = {}
        elif method == "session/new":
            assert Path(msg["params"]["cwd"]).resolve() == Path.cwd()
            server = msg["params"]["mcpServers"][0]
            assert server["name"].startswith("workbench-") and str(Path.cwd()) in server["args"]
            bound_name = server["name"]
            result = dict(sessionId="test", models=dict(availableModels=[
                dict(modelId="gpt-example", name="GPT"), dict(modelId="claude-opus", name="Claude"),
                dict(modelId="orchestrator-neon", name="Orchestrator"), dict(modelId="gemini-test", name="Gemini")]))
        elif method == "session/set_model":
            assert msg["params"]["modelId"] == "gemini-test"
            result = {}
        elif method == "session/prompt":
            text = msg["params"]["prompt"][0]["text"]
            assert (bound_name in text) == ("prompt_id" not in locals())
            assert "test" in text
            prompt_id = msg["id"]
            emit(id=91, method="session/request_permission", params=dict(sessionId="test",
                 toolCall=dict(toolCallId="tool", title="Edit sample.txt", content=[
                     dict(type="diff", path="sample.txt", oldText="a", newText="b")]),
                 options=[dict(optionId="yes", kind="allow_once", name="Allow"),
                          dict(optionId="always", kind="allow_always", name="Always")]))
            continue
        elif msg.get("id") == 91:
            decision=msg["result"]["outcome"]
            if decision["outcome"] == "selected":
                assert decision["optionId"] == "yes"
            for update in [dict(sessionUpdate="tool_call", toolCallId="tool", title="Edit sample.txt"),
                           dict(sessionUpdate="tool_call_update", toolCallId="tool", status="completed"),
                           dict(sessionUpdate="agent_message_chunk", content=dict(type="text",text="done"))]:
                emit(method="session/update", params=dict(sessionId="test",update=update))
            emit(id=prompt_id,result=dict(stopReason="end_turn"))
            continue
        else:
            raise AssertionError(method)
        emit(id=msg["id"], result=result)


class TestAntigravity(unittest.TestCase):
    def until(self, chat, key, value):
        for _ in range(250):
            state = chat.snapshot()
            if state[key] == value: return state
            time.sleep(.02)
        self.fail(f"Timed out waiting for {key}; phase={state['phase']}")

    def test_checkout_scope(self):
        from worktree_runner import connector_scope, project_workdirs
        with tempfile.TemporaryDirectory() as base:
            parent = Path(base).resolve()
            repo, checkout, sibling = (parent / name for name in ("repo", "preview", "other"))
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                            "commit", "--allow-empty", "-qm", "fixture"], check=True)
            subprocess.run(["git", "-C", str(repo), "worktree", "add", "--quiet", "--detach", str(checkout)], check=True)
            subprocess.run(["git", "init", "-q", str(sibling)], check=True)
            nested = checkout / "src"
            nested.mkdir()
            self.assertEqual(connector_scope(repo, nested, [parent, repo]), (repo, checkout))
            self.assertEqual(connector_scope(parent, nested, [parent, repo]), (repo, checkout))
            self.assertEqual(project_workdirs(repo), [repo, checkout])
            self.assertEqual(connector_scope(parent, checkout, [parent, repo]), (repo, checkout))
            self.assertEqual(connector_scope(parent, repo, [parent, repo]), (repo, repo))
            self.assertEqual(connector_scope(parent, parent, [parent, repo]), (parent, parent))
            chat = AntigravityChat(repo)
            with self.assertRaises(ValueError):
                chat.connect({"workdir": str(sibling)})
            self.assertIsNone(chat.proc)

    def test_system_route_is_limited_to_enrolled_workdirs(self):
        with tempfile.TemporaryDirectory() as project, patch("windows_project_scope.required", return_value=False):
            chat = AntigravityChat(project)
            with self.assertRaisesRegex(ValueError, "已隔离"):
                chat.connect({"workdir": project, "network_route": "system"})
            self.assertIsNone(chat.proc)

    def test_turn_and_permission(self):
        route = patch("antigravity_acp.check_personal_route")
        route.start()
        self.addCleanup(route.stop)
        launch = subprocess.Popen
        with tempfile.TemporaryDirectory() as project:
            chat = AntigravityChat(project)
            try:
                with patch("antigravity_acp.executable",return_value="agy"), patch(
                    "antigravity_acp.subprocess.Popen",
                    side_effect=lambda args, **kw: launch([sys.executable, "-X", "utf8", "-B", __file__, "--peer"], **kw)):
                    chat.action("connect", {})
                s = self.until(chat, "phase", "ready")
                self.assertEqual([m["id"] for m in s["models"]],["claude-opus", "orchestrator-neon", "gemini-test"])
                self.assertFalse(s["model"])
                args=dict(session=s["session"], model="gemini-test")
                with self.assertRaises(ValueError): chat.action("prompt", args | dict(text="before selection"))
                with self.assertRaises(ValueError): chat.action("model", args | dict(session="stale"))
                chat.action("model",args)
                self.until(chat,"model","gemini-test")
                for choice in ("yes", None):
                    chat.action("prompt",args | dict(text="test"))
                    for _ in range(250):
                        if pending:=chat.snapshot()["permissions"]: break
                        time.sleep(.02)
                    self.assertEqual([o["id"] for o in pending[0]["options"]],["yes"])
                    self.assertIn("sample.txt",pending[0]["detail"])
                    with self.assertRaises(ValueError): chat.action("permission",args | dict(id=91, choice="always"))
                    chat.action("permission",args | dict(id=91,choice=choice))
                    s=self.until(chat,"phase","ready")
                    self.assertFalse(s["permissions"])
                    self.assertEqual(s["messages"][-1]["text"],"done")
                    self.assertEqual(next(r for r in s["messages"] if r.get("tool"))["status"],"completed")
            finally:
                chat.stop()


if __name__ == "__main__":
    if "--peer" in sys.argv: peer()
    else: unittest.main()

