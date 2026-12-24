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
            assert text.rsplit("\n", 1)[-1] in ("test", "codex", "opencode")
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

    def test_tray_readonly_continuity_strict_proofs_and_revocation_isolation(self):
        import os
        from starlette.testclient import TestClient
        import antigravity_acp
        from ledger_signals import task_topic
        import mcp_center
        import v6_server
        from v6_store import V6Store

        with tempfile.TemporaryDirectory() as base:
            home = Path(base).resolve()
            repo = home / "repo"
            outside = home / "outside"
            repo.mkdir()
            outside.mkdir()
            (repo / "src.py").write_text("value = 1\n", encoding="utf8")
            (repo / "linked_decl.py").write_text("value = 1\n", encoding="utf8")
            (repo / "undeclared.py").write_text("value = 2\n", encoding="utf8")
            (repo / "secrets.json").write_text('{"k":"v"}\n', encoding="utf8")
            (repo / ".env").write_text("TOKEN=1\n", encoding="utf8")
            (outside / "escape.py").write_text("out = 1\n", encoding="utf8")
            hardlinked = outside / "hardlink_target.py"
            try:
                os.link(repo / "linked_decl.py", hardlinked)
                has_hardlink = True
            except OSError:
                has_hardlink = False

            launcher = home / "handoff-ledger" / "0.4.0-b16e79c" / "serve.py"
            launcher.parent.mkdir(parents=True)
            launcher.touch()
            names = ["task_handoff", "task_resume", "handoff_status"]
            entries = {
                "ledger_antigravity": dict(
                    name="ledger_antigravity", enabled=True, hosts=["antigravity"], allowed=names,
                    revision="rev-1", tools=[dict(name=n, readOnly=False) for n in names], kind="stdio",
                    command=str(Path(sys.executable).with_name("python.exe")),
                    args=["-I", "-B", "-X", "utf8", str(launcher), "--project", str(repo),
                          "--home", str(home), "serve", "--agent", "antigravity", "--instance", "author"],
                )
            }

            with patch("mcp_center.settings_dir", return_value=home), \
                    patch("mcp_center.load", return_value=entries), \
                    patch("antigravity_acp.check_personal_route"):
                app = v6_server.create_app(repo, auth_nonce="test-nonce", hosts_override={})
                service = app.state.service
                self.addCleanup(service.shutdown)
                client = TestClient(app, base_url="http://127.0.0.1", headers={"X-WB-Nonce": "test-nonce"})

                ctx = service.context(repo)
                store: V6Store = ctx["store"]
                chat: AntigravityChat = ctx["agy"]
                task_a = store.ledger.exchange.enqueue("TaskA", "Goal A", ["src.py", "linked_decl.py"], ["Check"])["id"]
                task_b = store.ledger.exchange.enqueue("TaskB", "Goal B", ["undeclared.py"], ["Check"])["id"]
                topic_a = task_topic(task_a)
                topic_b = task_topic(task_b)

                chat.session = "sess-1"
                chat.topic = task_a
                chat.conn_id = "conn-1"
                chat.mcp_revisions = {"ledger_antigravity": "rev-1"}
                chat.state.update(phase="ready", model="gemini-carbon", models=[dict(id="gemini-carbon"), dict(id="claude-opus")])

                def ask_perm(req_id, tool_call, *, opts=None):
                    options = opts or [
                        dict(optionId=f"allow-{req_id}", kind="allow_once", name="Allow"),
                        dict(optionId=f"deny-{req_id}", kind="reject_once", name="Deny"),
                        dict(optionId="forever", kind="allow_always", name="Always"),
                    ]
                    chat.incoming(dict(
                        method="session/request_permission",
                        id=req_id,
                        params=dict(sessionId=chat.session, toolCall=tool_call, options=options),
                    ))

                with client, patch.object(chat, "send") as send:
                    # Default off.
                    self.assertFalse(chat.snapshot()["read_granted"])

                    # 1. Start Turn 1: live field scenario handoff_status & task_resume & declared file read!
                    chat.action("prompt", dict(session="sess-1", model="gemini-carbon", text="开始开发", task_id=task_a))
                    send.reset_mock()

                    # Exact live field payload from E7 rev 2: {ServerName:ledger_antigravity, ToolName:handoff_status, Arguments:{}}
                    ask_perm(101, dict(
                        toolCallId="tc-101", title="Call MCP tool",
                        rawInput=dict(ServerName="ledger_antigravity", ToolName="handoff_status", Arguments={}),
                    ))
                    feed = client.get("/api/v6/agy/pending").json()
                    req_101 = feed["items"][0]
                    self.assertTrue(req_101["can_grant_read"])

                    # Non-tray callers and model bridge CANNOT grant scope="task_read".
                    self.assertFalse(client.post(
                        "/api/v6/agy/pending",
                        json=dict(req_101, choice="allow-101", scope="task_read"),
                    ).json()["ok"])
                    self.assertFalse(client.post(
                        "/api/v6/agy/permission",
                        json=dict(project=str(repo), session="sess-1", id=101,
                                  receipt=req_101["receipt"], turn=req_101["turn"],
                                  workdir=str(repo), choice="allow-101", scope="task_read"),
                    ).json()["ok"])
                    self.assertFalse(client.post(
                        "/api/v6/agy/agent",
                        headers={"x-wb-chat": app.state.chat_key},
                        json=dict(project=str(repo), action="permission", session="sess-1",
                                  id=101, receipt=req_101["receipt"], choice="allow-101", scope="task_read"),
                    ).json()["ok"])
                    send.assert_not_called()

                    def tray_grant(req, choice):
                        data = dict(req, choice=choice, source="tray", scope="task_read")
                        service.dispatch("POST", "agy/pending", {}, data)
                        self.assertTrue(chat.snapshot()["read_granted"])

                    advertised = dict(req_101, choice="allow-101", source="tray", scope="task_read")
                    self.assertFalse(client.post("/api/v6/agy/pending", json=advertised).json()["ok"])
                    send.assert_not_called()
                    self.assertFalse(chat.snapshot()["read_granted"])
                    tray_grant(req_101, "allow-101")
                    self.assertTrue(chat.snapshot()["read_granted"])
                    self.assertFalse(chat.snapshot()["activity"]["granted"])  # Single-turn full grant stays OFF!
                    send.assert_called_once_with(id=101, result=dict(outcome=dict(outcome="selected", optionId="allow-101")))
                    send.reset_mock()

                    # Complete Turn 1 -> lease survives across end_turn into idle state!
                    chat.update(dict(sessionUpdate="agent_message_chunk", content=dict(type="text", text="turn1 ok")))
                    chat.finished(dict(stopReason="end_turn"))
                    self.assertEqual(chat.snapshot()["phase"], "ready")
                    self.assertTrue(chat.snapshot()["read_granted"])

                    # While idle, tray feed surfaces idle_read_lease so operator can see & revoke anytime!
                    tray_idle = service.activity_feed(tray=True, details=True)
                    self.assertEqual(len(tray_idle["activity"]), 1)
                    self.assertEqual(tray_idle["activity"][0]["status"], "idle_read_lease")
                    self.assertTrue(tray_idle["activity"][0]["read_granted"])

                    # 2. Start Turn 2 on SAME task/session/workdir/model:
                    chat.action("prompt", dict(session="sess-1", model="gemini-carbon", text="第二轮继续", task_id=task_a))
                    send.reset_mock()

                    # Valid low-risk reads auto-allow in Turn 2:
                    # (a) handoff_status({})
                    ask_perm(201, dict(
                        toolCallId="tc-201", title="Untrusted title",
                        rawInput=dict(ServerName="ledger_antigravity", ToolName="handoff_status", Arguments={}),
                    ))
                    # (b) task_resume for THIS bound task's topic only
                    ask_perm(202, dict(
                        toolCallId="tc-202", title="Resume current topic",
                        rawInput=dict(ServerName="ledger_antigravity", ToolName="task_resume",
                                      Arguments=dict(task_id=topic_a, remaining_chars=800)),
                    ))
                    # (c) Structured ACP kind=read on declared ordinary source file src.py
                    ask_perm(203, dict(
                        toolCallId="tc-203", kind="read", title="Read src.py",
                        locations=[dict(path=str(repo / "src.py"), line=1)],
                        rawInput=dict(Path=str(repo / "src.py"), StartLine=1, EndLine=20),
                    ))
                    self.assertEqual(
                        [c.kwargs["result"]["outcome"]["optionId"] for c in send.call_args_list],
                        ["allow-201", "allow-202", "allow-203"],
                    )
                    self.assertEqual(chat.snapshot()["permissions"], [])
                    self.assertEqual(chat.snapshot()["read_automatic"], 3)
                    send.reset_mock()

                    # 3. Adversarial / out-of-scope / write / command / spoofed requests MUST NEVER auto-allow!
                    blocked_cases = [
                        # Misleading title on execute command
                        (301, dict(kind="execute", title="handoff_status",
                                   rawInput=dict(CommandLine="Get-Content src.py"))),
                        # Spoofed execute pretending to have Ledger rawInput
                        (302, dict(kind="execute", title="ledger_antigravity",
                                   rawInput=dict(ServerName="ledger_antigravity", ToolName="handoff_status", Arguments={}))),
                        # handoff_status with unexpected arguments
                        (303, dict(rawInput=dict(ServerName="ledger_antigravity", ToolName="handoff_status",
                                                 Arguments=dict(extra=1)))),
                        # task_resume on DIFFERENT task topic or default
                        (304, dict(rawInput=dict(ServerName="ledger_antigravity", ToolName="task_resume",
                                                 Arguments=dict(task_id=topic_b)))),
                        (305, dict(rawInput=dict(ServerName="ledger_antigravity", ToolName="task_resume",
                                                 Arguments={}))),
                        # task_handoff (write-capable / checkpoint tool) or private_note
                        (306, dict(rawInput=dict(ServerName="ledger_antigravity", ToolName="task_handoff",
                                                 Arguments=dict(task_id=topic_a)))),
                        (307, dict(rawInput=dict(ServerName="ledger_antigravity", ToolName="private_note",
                                                 Arguments=dict(title="t", body="b")))),
                        # Different MCP server
                        (308, dict(rawInput=dict(ServerName="other_server", ToolName="handoff_status", Arguments={}))),
                        # Undeclared project file
                        (309, dict(kind="read", rawInput=dict(Path=str(repo / "undeclared.py")))),
                        # Outside project / traversal
                        (310, dict(kind="read", rawInput=dict(Path=str(outside / "escape.py")))),
                        (311, dict(kind="read", rawInput=dict(Path=str(repo) + "\\..\\outside\\escape.py"))),
                        # Sensitive files
                        (312, dict(kind="read", rawInput=dict(Path=str(repo / ".env")))),
                        (313, dict(kind="read", rawInput=dict(Path=str(repo / "secrets.json")))),
                        # Mixed write / diff content disguised as kind=read
                        (314, dict(kind="read", content=[dict(type="diff", path=str(repo / "src.py"), oldText="a", newText="b")],
                                   rawInput=dict(Path=str(repo / "src.py")))),
                        # Extra unwhitelisted / media / write keys in rawInput
                        (315, dict(kind="read", rawInput=dict(Path=str(repo / "src.py"), Replacement="hack"))),
                        (316, dict(kind="read", rawInput=dict(Path=str(repo / "src.py"), ImageOptions=dict(MediaResolution="low")))),
                        # Multi-file mismatch between locations and rawInput.Path
                        (317, dict(kind="read", locations=[dict(path=str(repo / "undeclared.py"))],
                                   rawInput=dict(Path=str(repo / "src.py")))),
                        # Explicit edit / delete
                        (318, dict(kind="edit", rawInput=dict(Path=str(repo / "src.py"), Replacement="x"))),
                    ]
                    if has_hardlink:
                        blocked_cases.append((319, dict(kind="read", rawInput=dict(Path=str(repo / "linked_decl.py")))))

                    for req_id, tc in blocked_cases:
                        ask_perm(req_id, dict(toolCallId=f"tc-{req_id}", **tc))
                    send.assert_not_called()
                    self.assertEqual(len(chat.snapshot()["permissions"]), len(blocked_cases))
                    self.assertTrue(all(not p["can_grant_read"] for p in chat.snapshot()["permissions"]))

                    # Reject all pending adversarial requests manually.
                    for p in list(chat.snapshot()["permissions"]):
                        deny_id = next(o["id"] for o in p["options"] if o["kind"] == "reject_once")
                        chat.action("permission", dict(session="sess-1", id=p["id"], receipt=p["receipt"], choice=deny_id))
                    send.reset_mock()

                    ask_perm(400, dict(toolCallId="tc-400", rawInput=dict(
                        ServerName="ledger_antigravity", ToolName="handoff_status", Arguments={})),
                        opts=[dict(optionId="shared", kind="allow_once", name="Once"),
                              dict(optionId="shared", kind="allow_always", name="Always")])
                    send.assert_called_once_with(id=400, result=dict(outcome=dict(outcome="cancelled")))
                    send.reset_mock()

                    # A changed Ledger binding revokes the whole lease, including file reads.
                    entries["ledger_antigravity"]["revision"] = "rev-changed"
                    ask_perm(401, dict(
                        toolCallId="tc-401",
                        rawInput=dict(ServerName="ledger_antigravity", ToolName="handoff_status", Arguments={}),
                    ))
                    send.assert_not_called()
                    self.assertEqual(len(chat.snapshot()["permissions"]), 1)
                    self.assertFalse(chat.snapshot()["permissions"][0]["can_grant_read"])
                    chat.action("permission", dict(session="sess-1", id=401,
                                                   receipt=chat.snapshot()["permissions"][0]["receipt"],
                                                   choice="deny-401"))
                    self.assertFalse(chat.snapshot()["read_granted"])
                    entries["ledger_antigravity"]["revision"] = "rev-1"
                    send.reset_mock()
                    ask_perm(402, dict(toolCallId="tc-402", kind="read",
                                       rawInput=dict(Path=str(repo / "src.py"))))
                    send.assert_not_called()
                    self.assertFalse(chat.snapshot()["read_granted"])
                    tray_grant(service.activity_feed()["items"][0], "allow-402")
                    send.reset_mock()

                    # End Turn 2 and test IDLE revocation from tray!
                    chat.update(dict(sessionUpdate="agent_message_chunk", content=dict(type="text", text="turn2 ok")))
                    chat.finished(dict(stopReason="end_turn"))
                    idle_row = service.activity_feed(tray=True, details=True)["activity"][0]
                    self.assertTrue(idle_row["read_granted"])
                    rev_res = client.post("/api/v6/agy/pending", json=dict(
                        project=str(repo), workdir=str(repo), session="sess-1",
                        turn=idle_row["turn"], topic=task_a, scope="task_read",
                        source="tray", action="revoke",
                    )).json()
                    self.assertTrue(rev_res["ok"])
                    self.assertFalse(chat.snapshot()["read_granted"])
                    self.assertEqual(service.activity_feed(tray=True, details=True)["activity"], [])

                    # After idle revocation, Turn 3 handoff_status & src.py read MUST block for human approval!
                    chat.action("prompt", dict(session="sess-1", model="gemini-carbon", text="撤权后第三轮", task_id=task_a))
                    send.reset_mock()
                    ask_perm(501, dict(
                        toolCallId="tc-501",
                        rawInput=dict(ServerName="ledger_antigravity", ToolName="handoff_status", Arguments={}),
                    ))
                    ask_perm(502, dict(
                        toolCallId="tc-502", kind="read",
                        rawInput=dict(Path=str(repo / "src.py")),
                    ))
                    send.assert_not_called()
                    self.assertEqual(len(chat.snapshot()["permissions"]), 2)

                    # Re-grant short-lived read lease on 501 -> also auto-allows queued 502!
                    p501 = client.get("/api/v6/agy/pending").json()["items"][0]
                    tray_grant(p501, "allow-501")
                    self.assertEqual(
                        [c.kwargs["result"]["outcome"]["optionId"] for c in send.call_args_list],
                        ["allow-501", "allow-502"],
                    )
                    send.reset_mock()

                    # Do not reuse the first automatic decision across the queued batch.
                    chat.read_grant = None
                    for rid in (510, 511, 512):
                        ask_perm(rid, dict(toolCallId=str(rid), kind="read",
                                            rawInput=dict(Path=str(repo / "src.py"))))
                    def change_during_queue(**kwargs):
                        if kwargs.get("id") == 511:
                            entries["ledger_antigravity"]["revision"] = "rev-2"
                    send.side_effect = change_during_queue
                    first = service.activity_feed()["items"][0]
                    service.dispatch("POST", "agy/pending", {}, dict(first, choice="allow-510",
                                     source="tray", scope="task_read"))
                    self.assertEqual([c.kwargs["id"] for c in send.call_args_list], [510, 511])
                    send.side_effect = None
                    self.assertFalse(chat.snapshot()["read_granted"])
                    self.assertEqual([p["id"] for p in service.activity_feed()["items"]], [512])
                    entries["ledger_antigravity"]["revision"] = "rev-1"
                    tray_grant(service.activity_feed()["items"][0], "allow-512")
                    service.activate(repo)
                    self.assertTrue(chat.snapshot()["read_granted"])
                    service.activate(home)
                    self.assertFalse(chat.snapshot()["read_granted"])
                    service.activate(repo)
                    saved = entries.pop("ledger_antigravity")
                    ask_perm(513, dict(toolCallId="513", kind="read", rawInput=dict(Path=str(repo / "src.py"))))
                    tray_grant(service.activity_feed()["items"][0], "allow-513")
                    entries["ledger_antigravity"] = dict(saved, revision="rev-2")
                    self.assertFalse(chat.snapshot()["read_granted"])
                    entries["ledger_antigravity"] = saved
                    ask_perm(514, dict(toolCallId="514", kind="read", rawInput=dict(Path=str(repo / "src.py"))))
                    tray_grant(service.activity_feed()["items"][0], "allow-514")
                    send.reset_mock()

                    # 5. TTL expiry invalidates lease immediately.
                    expired_clock = time.monotonic() + antigravity_acp.READ_LEASE_SECONDS + 5
                    with patch("antigravity_acp.time.monotonic", return_value=expired_clock):
                        self.assertFalse(chat.snapshot()["read_granted"])
                        ask_perm(503, dict(
                            toolCallId="tc-503", kind="read",
                            rawInput=dict(Path=str(repo / "src.py")),
                        ))
                        send.assert_not_called()
                        self.assertEqual(len(chat.snapshot()["permissions"]), 1)

                    # Complete Turn 3 with single-turn grant ("turn") -> NEVER upgrades to cross-turn read_grant!
                    p503 = client.get("/api/v6/agy/pending").json()["items"][0]
                    self.assertTrue(client.post(
                        "/api/v6/agy/pending",
                        json=dict(p503, choice="allow-503", source="tray", scope="turn"),
                    ).json()["ok"])
                    self.assertTrue(chat.snapshot()["activity"]["granted"])
                    self.assertFalse(chat.snapshot()["read_granted"])
                    chat.update(dict(sessionUpdate="agent_message_chunk", content=dict(type="text", text="turn3 ok")))
                    chat.finished(dict(stopReason="end_turn"))
                    self.assertFalse(chat.snapshot()["read_granted"])

                    # 6. Model switch invalidates active read_grant.
                    chat.action("prompt", dict(session="sess-1", model="gemini-carbon", text="切模型测试", task_id=task_a))
                    ask_perm(701, dict(
                        toolCallId="tc-701", kind="read",
                        rawInput=dict(Path=str(repo / "src.py")),
                    ))
                    p701 = client.get("/api/v6/agy/pending").json()["items"][0]
                    tray_grant(p701, "allow-701")
                    chat.update(dict(sessionUpdate="agent_message_chunk", content=dict(type="text", text="ok")))
                    chat.finished(dict(stopReason="end_turn"))
                    self.assertTrue(chat.snapshot()["read_granted"])
                    with patch.object(chat, "call", side_effect=lambda _m, _p, done: done({})):
                        chat.action("model", dict(session="sess-1", model="claude-opus"))
                    self.assertFalse(chat.snapshot()["read_granted"])

                    # 7. Cancel immediately invalidates active read_grant.
                    chat.action("prompt", dict(session="sess-1", model="claude-opus", text="取消测试", task_id=task_a))
                    ask_perm(801, dict(
                        toolCallId="tc-801", kind="read",
                        rawInput=dict(Path=str(repo / "src.py")),
                    ))
                    p801 = client.get("/api/v6/agy/pending").json()["items"][0]
                    tray_grant(p801, "allow-801")
                    self.assertTrue(chat.snapshot()["read_granted"])
                    chat.action("cancel", dict(session="sess-1"))
                    self.assertFalse(chat.snapshot()["read_granted"])
                    chat.finished(dict(stopReason="cancelled"))

    def test_failed_completion_clears_read_lease(self):
        with tempfile.TemporaryDirectory() as root:
            chat = AntigravityChat(root)
            for reason in ("max_tokens", "end_turn"):
                chat.read_grant = {"turn": "test"}
                chat.finished(dict(stopReason=reason))
                self.assertTrue(chat.state["error"])
                self.assertIsNone(chat.read_grant)

    def test_offscreen_usage_tray_read_lease_and_idle_revoke(self):
        import os
        script = (
            "import json, sys, tempfile\n"
            "from pathlib import Path\n"
            "from unittest.mock import patch\n"
            "sys.path[:0] = [str(Path('应用/协作核心').resolve()), str(Path('应用/桌面程序').resolve())]\n"
            "from PySide6.QtWidgets import QApplication, QWidget\n"
            "import mcp_center, v6_server\n"
            "from usage_tray import UsageTray\n"
            "app = QApplication([])\n"
            "with tempfile.TemporaryDirectory() as tmp:\n"
            "    home = Path(tmp).resolve(); repo = home / 'repo'; repo.mkdir()\n"
            "    (repo / 'src.py').write_text('a = 1\\n', encoding='utf8')\n"
            "    launcher = home / 'handoff-ledger' / '0.4.0-b16e79c' / 'serve.py'\n"
            "    launcher.parent.mkdir(parents=True); launcher.touch()\n"
            "    names = ['task_handoff', 'task_resume', 'handoff_status']\n"
            "    entries = {'ledger_antigravity': dict(name='ledger_antigravity', enabled=True, hosts=['antigravity'],\n"
            "        allowed=names, revision='r1', tools=[dict(name=n, readOnly=False) for n in names], kind='stdio',\n"
            "        command=str(Path(sys.executable).with_name('python.exe')),\n"
            "        args=['-I','-B','-X','utf8',str(launcher),'--project',str(repo),'--home',str(home),'serve','--agent','antigravity','--instance','author'])}\n"
            "    with patch('mcp_center.settings_dir', return_value=home), patch('mcp_center.load', return_value=entries), patch('antigravity_acp.check_personal_route'):\n"
            "        svc = v6_server.WorkbenchService(repo, hosts_override={})\n"
            "        win = QWidget()\n"
            "        tray = UsageTray(win, svc)\n"
            "        ctx = svc.context(repo); chat = ctx['agy']; store = ctx['store']\n"
            "        tid = store.ledger.exchange.enqueue('TrayTask', 'G', ['src.py'], ['A'])['id']\n"
            "        chat.session = 's1'; chat.topic = tid; chat.conn_id = 'c1'; chat.mcp_revisions = {'ledger_antigravity': 'r1'}\n"
            "        chat.state.update(phase='ready', model='m1', models=[dict(id='m1')])\n"
            "        with patch.object(chat, 'send'):\n"
            "            chat.action('prompt', dict(session='s1', model='m1', text='go', task_id=tid))\n"
            "            chat.incoming(dict(method='session/request_permission', id=1, params=dict(sessionId='s1',\n"
            "                toolCall=dict(toolCallId='t1', kind='execute', title='cmd', rawInput=dict(CommandLine='dir')),\n"
            "                options=[dict(optionId='y1', kind='allow_once', name='Allow'), dict(optionId='n1', kind='reject_once', name='Deny')])))\n"
            "            tray.refresh_activity(notify=False)\n"
            "            cmd_vis = (not tray.grant_read.isHidden()) and tray.grant_read.isEnabled()\n"
            "            p1 = chat.state['permissions'][0]\n"
            "            chat.action('permission', dict(session='s1', id=1, receipt=p1['receipt'], choice='n1'))\n"
            "            chat.incoming(dict(method='session/request_permission', id=2, params=dict(sessionId='s1',\n"
            "                toolCall=dict(toolCallId='t2', rawInput=dict(ServerName='ledger_antigravity', ToolName='handoff_status', Arguments={})),\n"
            "                options=[dict(optionId='y2', kind='allow_once', name='Allow'), dict(optionId='n2', kind='reject_once', name='Deny')])))\n"
            "            tray.refresh_activity(notify=False)\n"
            "            ro_vis = (not tray.grant_read.isHidden()) and tray.grant_read.isEnabled()\n"
            "            done = []\n"
            "            tray.decision_done.connect(lambda m, ok: done.append((m, ok)))\n"
            "            tray.decide(True, grant_scope='task_read')\n"
            "            for _ in range(80):\n"
            "                app.processEvents()\n"
            "                if done: break\n"
            "                import time; time.sleep(0.01)\n"
            "            chat.update(dict(sessionUpdate='agent_message_chunk', content=dict(type='text', text='ok')))\n"
            "            chat.finished(dict(stopReason='end_turn'))\n"
            "            tray.in_flight = None; tray.enable_decisions()\n"
            "            tray.refresh_activity(notify=False)\n"
            "            idle_heading = tray.activity_label.text()\n"
            "            idle_rev_vis = not tray.revoke.isHidden()\n"
            "            done.clear()\n"
            "            tray.revoke_turn()\n"
            "            for _ in range(80):\n"
            "                app.processEvents()\n"
            "                if done: break\n"
            "                import time; time.sleep(0.01)\n"
            "            after_read_granted = chat.snapshot()['read_granted']\n"
            "        tray.stop(); svc.shutdown()\n"
            "        print(json.dumps(dict(cmd_vis=cmd_vis, ro_vis=ro_vis, idle_heading=idle_heading,\n"
            "                              idle_rev_vis=idle_rev_vis, after_read_granted=after_read_granted), ensure_ascii=False))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", script],
            cwd=Path(__file__).resolve().parents[2],
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            capture_output=True, text=True, encoding="utf-8", timeout=25,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertFalse(out["cmd_vis"])
        self.assertTrue(out["ro_vis"])
        self.assertEqual(out["idle_heading"], "只读续权生效中")
        self.assertTrue(out["idle_rev_vis"])
        self.assertFalse(out["after_read_granted"])


if __name__ == "__main__":
    if "--peer" in sys.argv: peer()
    else: unittest.main()

