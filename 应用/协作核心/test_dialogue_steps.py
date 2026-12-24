import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from cli_dialogue import NativeReply
from dialogue_steps import DialogueSteps
from task_dialogue import Turn, rows, native_chat
from v6_store import V6Store


class DialogueStepTests(unittest.TestCase):
    def test_codex_stream_process(self):
        from v6_runner import StreamingExecutor, _spawn
        from dialogue_steps import command_label
        self.assertEqual(command_label('pwsh.exe -Command "Get-Content demo/SKILL.md"'), "读取技能说明")
        self.assertEqual(command_label('git diff --stat'), "检查代码改动")
        self.assertEqual(command_label('npm run build'), "构建项目")
        self.assertEqual(command_label('cat a && echo b'), "运行命令")
        events = [
            dict(type="thread.started", thread_id="fixture"),
            dict(type="item.started", item=dict(type="command_execution", id="a",command="npm test",status="in_progress")),
            dict(type="item.completed", item=dict(type="command_execution",id="a",exit_code=0,status="completed")),
            dict(type="item.completed", item=dict(type="agent_message",text="answer",id="b")),
            dict(type="turn.completed")
        ]
        script = "import sys;sys.stdin.read();print(" + repr("\n".join(map(json.dumps, events))) + ")"
        def fixture(cmd, cwd, env):
            return _spawn([sys.executable, "-c", script], cwd, env)
        with tempfile.TemporaryDirectory() as folder, patch("v6_runner._spawn", side_effect=fixture), \
                patch("workbench_health.guard_codex"), patch("v6_runner.shutil.which",return_value="fixture"):
            store = V6Store(Path(folder))
            turn = Turn(store, "task", "codex", "model", "hello", {})
            result = StreamingExecutor()(dict(host="codex",model="model",effort="medium"), store.project,
                        turn.prompt, lambda *_: None, threading.Event(), read_only=True, prepared_context=True,
                        on_native_session=turn.bind,on_tool=turn.observe_tool)
            self.assertTrue(result["ok"])
            self.assertEqual(result["output"], "answer")
            self.assertEqual(rows(store,"task","codex")[0]["steps"], [dict(label="运行测试",status="completed")])

    def test_update_in_place_and_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            store = V6Store(Path(folder))
            turn = Turn(store, "task", "codex", "model", "hello", {})
            def read():
                return rows(store, "task", "codex")[0]
            self.assertEqual(read()["steps"], [])
            item = dict(id="not-stored", type="command_execution", command="not-stored")
            turn.observe_tool(dict(type="item.started", item=item))
            self.assertEqual(read()["steps"], [dict(label="运行命令", status="running")])
            self.assertIsNone(read()["first_ms"])
            turn.observe_tool(dict(type="item.started", item=dict(type="web_search", id="b")))
            turn.observe_tool(dict(type="item.completed", item=dict(item, status="completed", exit_code=2)))
            turn.observe_tool(dict(type="item.started", item=item))
            turn.observe_tool(dict(type="item.completed", item=dict(type="reasoning", id="c")))
            turn.visible("answer")
            turn.finish("completed")
            store = V6Store(Path(folder))
            self.assertEqual(read()["steps"], [dict(label="运行命令", status="failed"), dict(label="搜索资料", status="unknown")])
            self.assertNotIn("not-stored", json.dumps(read()))
            self.assertEqual(read()["answer"], "answer")
            self.assertEqual(rows(store, "other", "codex"), [])
            self.assertEqual(rows(store, "task", "gemini"), [])

    def test_chat_callback_and_success(self):
        with tempfile.TemporaryDirectory() as folder:
            store = V6Store(Path(folder), hosts_override={"codex":True})
            store.upsert_model(dict(host="codex", model="fixture", enabled=True))
            (Path(folder) / "file.md").write_text("ok")
            task = store.ledger.exchange.enqueue("example", "goal", ["file.md"], ["verify"])["id"]
            def execute(selection, cwd, prompt, emit, cancel, **kw):
                kw["on_native_session"]("example")
                kw["on_tool"](dict(type="item.completed", item=dict(type="file_change",id="x")))
                emit("stdout", "ok")
                return dict(ok=True)
            with patch("v6_runner.StreamingExecutor.__call__", side_effect=execute), patch("harness_keys.session_scope", return_value=""):
                events = []
                native_chat(store, dict(task_id=task, text="test", model="fixture"), threading.Event(), report=events.append)
            self.assertEqual([r["status"] for r in events], ["running","running","completed"])
            self.assertFalse(events[0]["steps"])
            self.assertEqual(events[1]["steps"], [dict(label="编辑文件",status="completed")])
            self.assertEqual(events[-1]["host"], "codex")
            self.assertEqual(events[-1]["task_title"], "example")
            self.assertIsNotNone(events[-1]["ended"])
            self.assertEqual(rows(store, task, "codex")[0]["steps"], [dict(label="编辑文件",status="completed")])

    def test_confirm_session_before_cli_tool_events(self):
        for host in ("claude", "gemini"):
            steps = DialogueSteps(host)
            reply = NativeReply(host, "session", None, lambda *_: None, on_tool=steps.observe)
            start = dict(type="tool_use", tool_id="a", tool_name="read_file")
            end = dict(type="tool_result", tool_id="a", status="success")
            if host == "claude":
                start = dict(type="assistant", message=dict(content=[dict(type="tool_use", id="a", name="Read")]))
                end = dict(type="user", message=dict(content=[dict(type="tool_result", tool_use_id="a")]))
            reply.event(start)
            self.assertFalse(steps.items)
            reply.event(dict(type="init", session_id="session"))
            reply.event(start)
            self.assertEqual(steps.items["a"]["status"], "running")
            reply.event(end)
            self.assertEqual(steps.items["a"], dict(label="读取文件",status="completed"))

    def test_acp_and_opencode(self):
        steps = DialogueSteps("workbuddy")
        steps.observe(dict(sessionUpdate="tool_call", toolCallId="x", kind="edit"))
        steps.observe(dict(sessionUpdate="tool_call_update", toolCallId="x", status="cancelled"))
        self.assertEqual(steps.items["x"], dict(label="编辑文件", status="cancelled"))
        steps = DialogueSteps("opencode")
        for n in range(65):
            steps.observe(dict(type="tool_use", part=dict(callID=str(n), tool="grep", state=dict(status="running"))))
        steps.observe(dict(type="tool_use", part=dict(callID="0", tool="grep", state=dict(status="completed"))))
        self.assertEqual(steps.items["0"], dict(label="检索内容", status="completed"))
        self.assertTrue(steps.omitted)
        self.assertEqual(len(steps.items), 64)
