"""Offline V6 integration regression: no authenticated model invocation required."""
from __future__ import annotations

import asyncio
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parent
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

import httpx
from starlette.testclient import TestClient
from github_backup import stage_clean_workbench
from v6_collector import NativeCollector
from v6_runner import EventBus, RunManager, StreamingExecutor, TerminalManager, compress_context, _spawn
from v6_server import create_app, ServerHandle
from v6_store import V6Store, EFFORTS, ZONE, dumps

HOSTS = {h: True for h in EFFORTS}


def fake_runner(selection, cwd, prompt, emit, cancel_event, **kwargs):
    emit("thinking", "正在检查目标\n")
    emit("tool", "离线执行器\n")
    emit("stderr", "诊断流\n")
    text = '{"verdict":"accepted","summary":"证据与目标一致"}' if kwargs.get("read_only") else "已完成阶段"
    emit("stdout", text)
    return dict(ok=True, output=text, usage=dict(input_tokens=12, output_tokens=8))


def stage(sid="s1", depends=None, **kwargs):
    return dict(stage_id=sid, title=sid, depends_on=depends, host="codex", model="gpt-6-astra",
                effort="high", prompt=f"完成 {sid}", expected_artifacts=[], context_block_ids=[]) | kwargs


class V6BackendTests(unittest.TestCase):
    def setUp(self):
        temp_root = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())).resolve() / "Temp/opencode"
        temp_root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="v6-test-", dir=temp_root)
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()
        self.store = V6Store(self.root, hosts_override=HOSTS)
        self.managers = []

    def tearDown(self):
        for manager in self.managers:
            manager.shutdown()
        self.temp.cleanup()

    def manager(self, executor=fake_runner):
        manager = RunManager(self.store, runner_override=executor)
        self.managers.append(manager)
        return manager

    def client(self, executor=fake_runner, **kwargs):
        app = create_app(self.root, runner_override=executor, hosts_override=HOSTS, **kwargs)
        client = TestClient(app, base_url="http://127.0.0.1")
        client.headers["X-WB-Nonce"] = app.state.auth_nonce
        return client, app

    def git(self, *args):
        proc = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    def init_git(self):
        self.git("init")
        self.git("config", "user.name", "V6 Test")
        self.git("config", "user.email", "v6@localhost")
        self.git("config", "commit.gpgsign", "false")
        (self.root / ".gitignore").write_text(".workbench/\n.workbench-memory/\n.workbench-connector/\n", encoding="utf-8")
        (self.root / "base.txt").write_text("baseline\n", encoding="utf-8")
        self.git("add", ".gitignore", "base.txt")
        self.git("commit", "-m", "baseline")

    def test_global_permission_binds_project_session_and_request(self):
        client, app = self.client()
        service = app.state.service
        other = self.root / "example"
        other.mkdir()
        chat = service.context(other)["agy"]
        chat.session = "example-session"
        chat.state["permissions"] = [dict(id=3, title="git status", detail="status --short",
            options=[dict(id="yes", name="Allow", kind="allow_once")])]
        with client, patch.object(chat, "send") as send:
            path = "/api/v6/agy/pending"
            item, = client.get(path).json()["items"]
            self.assertEqual(item["project"], str(other))
            for changes in (dict(session="expired"), dict(title="changed"), dict(workdir=str(self.root)), dict(project=str(self.root))):
                self.assertFalse(client.post(path, json=dict(item, choice="yes") | changes).json()["ok"])
            send.assert_not_called()
            self.assertTrue(client.post(path, json=dict(item, choice="yes")).json()["ok"])
            send.assert_called_once_with(id=3, result=dict(outcome=dict(outcome="selected", optionId="yes")))
            self.assertEqual(client.get(path).json()["items"], [])
            self.assertEqual(service.active_project, self.root)

    def test_desktop_turn_grant_and_feed(self):
        client, app = self.client()
        chat = app.state.service.context()["agy"]
        chat.session = "sample"
        chat.topic = "test"
        chat.state.update(phase="ready", model="mock", models=[dict(id="mock")])
        path = "/api/v6/agy/pending"
        def prompt():
            chat.action("prompt", dict(session="sample", model="mock", text="fixture"))
        def ask(n, kind="execute"):
            chat.incoming(dict(method="session/request_permission", id=n, params=dict(sessionId="sample",
                toolCall=dict(kind=kind, toolCallId=str(n), title="test", rawInput={"command":"fixture-only"}),
                options=[dict(optionId="yes"+str(n), kind="allow_once", name="Allow"),
                         dict(optionId="no", kind="reject_once", name="Deny"),
                         dict(optionId="forever", kind="allow_always", name="Always")])))
        def feed():
            return client.get(path).json()
        with client, patch.object(chat,"send") as send, patch("antigravity_acp.check_personal_route"):
            prompt()
            ask(1)
            ask(2)
            item = feed()["items"][0]
            grant = dict(item, choice="yes1", scope="turn")
            send.reset_mock()
            for changes in (dict(turn="old"),dict(receipt="old"),dict(choice="no"),dict(choice="forever"),
                            dict(session="old"),dict(workdir="old")):
                self.assertFalse(client.post(path,json=grant | changes).json()["ok"])
            send.assert_not_called()
            self.assertTrue(client.post(path,json=grant).json()["ok"])
            ask(3)
            self.assertEqual([c.kwargs["result"]["outcome"]["optionId"] for c in send.call_args_list],
                             ["yes1","yes2","yes3"])
            self.assertFalse(feed()["items"])
            chat.update(dict(sessionUpdate="tool_call_update", toolCallId="3", status="completed"))
            run, = feed()["activity"]
            self.assertTrue(run["granted"])
            self.assertEqual(run["automatic"], 2)
            self.assertEqual(run["steps"][-1]["status"], "completed")
            self.assertNotIn("fixture-only", json.dumps(run))
            ask(4, "delete")
            self.assertFalse(feed()["items"][0]["can_grant"])
            self.assertTrue(client.post(path,json=dict(item,action="revoke")).json()["ok"])
            ask(5)
            self.assertEqual(len(feed()["items"]),2)
            chat.finished(dict(stopReason="cancelled"))
            self.assertFalse(feed()["activity"][0]["granted"])
            prompt()
            ask(1)
            self.assertFalse(client.post(path,json=grant).json()["ok"])
            second = feed()["items"][0]
            self.assertTrue(client.post(path,json=dict(second,choice="yes1",scope="turn")).json()["ok"])
            chat.action("cancel",dict(session="sample"))
            self.assertFalse(feed()["activity"][0]["granted"])
            ask(6)
            self.assertEqual(send.call_args.kwargs["result"]["outcome"]["outcome"],"cancelled")
            chat.finished(dict(stopReason="cancelled"))
            prompt()
            ask(1)
            self.assertEqual(len(feed()["items"]),1)
            self.assertEqual(len(feed()["activity"][0]["steps"]),1)
            chat.stop()
            self.assertEqual(feed()["activity"],[])

    def test_registered_directory_hierarchy_and_removal(self):
        from worktree_runner import add_workspace_root
        parent = self.root.parent / "sample"
        child = parent / "apps" / "sample-app"
        neighbor = self.root.parent / "sample-extra"
        child.mkdir(parents=True)
        neighbor.mkdir()
        client, app = self.client()
        for folder in (child, neighbor, parent):
            add_workspace_root(self.root, folder)
        marker = child / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        (parent / ".workbench").mkdir()
        (parent / ".workbench/rules.md").write_text("---\nretention_days: 70\nversion_control: none\n---", encoding="utf-8")
        (child / ".workbench").mkdir()
        (child / ".workbench/rules.md").write_text("---\nretention_days: 90\n---", encoding="utf-8")
        python = parent / ".venv/Scripts/python.exe"
        python.parent.mkdir(parents=True)
        python.touch()
        with client:
            def rows():
                return {r["path"]: r for r in client.get("/api/v6/bootstrap").json()["projects"]}
            def post(op, path):
                response = client.post("/api/v6/projects/" + op, json=dict(path=str(path)))
                if "project_epoch" in response.json():
                    client.headers["X-WB-Project-Epoch"] = str(response.json()["project_epoch"])
                return response
            initial = rows()
            self.assertEqual(initial[str(child)]["parent_path"], str(parent))
            self.assertEqual(initial[str(child)]["relative_label"], str(child.relative_to(parent)))
            self.assertIsNone(initial[str(neighbor)]["parent_path"])
            self.assertTrue(initial[str(self.root)]["primary"])
            self.assertFalse(post("remove", self.root).json()["ok"])
            with patch("v6_server.os.startfile", create=True) as open_folder:
                self.assertTrue(post("open", child).json()["ok"])
                self.assertFalse(post("open", child.parent).json()["ok"])
                open_folder.assert_called_once_with(str(child), "explore")
            post("select", child).raise_for_status()
            view = client.get("/api/v6/files/tree").json()
            self.assertEqual(view["rules"]["values"]["retention_days"], 90)
            self.assertEqual(view["rules"]["values"]["version_control"], "none")
            self.assertIn(str(parent), view["rules"]["sources"]["version_control"])
            self.assertEqual(view["env"]["python_executable"], str(python))
            self.assertEqual(post("remove", child).json()["active_project"]["path"], str(parent))
            self.assertNotIn(str(child), rows())
            post("select", child).raise_for_status()
            self.assertEqual(post("remove", parent).json()["active_project"]["path"], str(child))
            self.assertIsNone(rows()[str(child)]["parent_path"])
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")
            neighbor.rmdir()
            self.assertFalse(rows()[str(neighbor)]["available"])
            self.assertFalse(post("open", neighbor).json()["ok"])
            self.assertTrue(post("remove", neighbor).json()["ok"])
            self.assertEqual(post("remove", child).json()["active_project"]["path"], str(self.root))

    def test_project_epoch_rejects_late_http_and_stream_even_after_return(self):
        other = Path(self.temp.name) / "epoch-other"
        other.mkdir()
        client, app = self.client()
        header = "X-WB-Project-Epoch"
        with client, patch("project_setup.setup", return_value={}):
            initial = client.get("/api/v6/bootstrap").json()["project_epoch"]
            self.assertEqual(initial, 0)
            client.headers[header] = str(initial)
            b = client.post("/api/v6/projects/select", json={"path": str(other)}).json()
            self.assertGreater(b["project_epoch"], initial)
            runner = app.state.service.context()["runs"]
            with patch.object(runner, "create", return_value={}) as create:
                for value in ("0", "", "01", "-1", "x", None):
                    if value is None:
                        client.headers.pop(header)
                    else:
                        client.headers[header] = value
                    for route in ("runs", "files/tree", "memory", "handoff", "events?project_epoch=0"):
                        self.assertEqual(client.get("/api/v6/" + route).status_code, 409, route)
                    for route in ("runs", "memory/canvas", "terminal/start", "projects/remove"):
                        self.assertEqual(client.post("/api/v6/" + route, json={}).status_code, 409, route)
                create.assert_not_called()
                self.assertEqual(client.get("/api/v6/bootstrap").json()["active_project"]["path"], str(other))
                client.headers[header] = str(b["project_epoch"])
                self.assertEqual(client.post("/api/v6/runs", json={}).status_code, 200)
                create.assert_called_once()
            a = client.post("/api/v6/projects/select", json={"path": str(self.root)}).json()
            self.assertGreater(a["project_epoch"], b["project_epoch"])
            client.headers[header] = str(initial)
            self.assertEqual(client.get("/api/v6/runs").status_code, 409)
            self.assertEqual(client.get("/api/v6/events").status_code, 409)
            client.headers[header] = str(a["project_epoch"])
            self.assertEqual(client.get("/api/v6/runs").status_code, 200)

    def test_project_selection_rechecks_epoch_after_directory_picker(self):
        other = Path(self.temp.name) / "picker-other"
        other.mkdir()
        client, app = self.client()
        service = app.state.service
        def pick():
            with service.project_lock:
                service.context(other)
                service.activate(other)
            return str(self.root)
        service.pick_directory = pick
        with client, patch("project_setup.setup") as register:
            response = client.post("/api/v6/projects/select", json={"pick_dialog": True})
            self.assertEqual(response.status_code, 409)
            register.assert_not_called()
            self.assertEqual(service.active_project, other)

    def test_stale_task_writes_never_reach_active_project(self):
        client, app = self.client()
        other = Path(self.temp.name) / "other"
        other.mkdir()
        with client:
            client.post("/api/v6/projects/select", json={"path": str(other)}).raise_for_status()
            client.headers["X-WB-Project-Epoch"] = str(client.get("/api/v6/bootstrap").json()["project_epoch"])
            runner = app.state.service.context()["runs"]
            with patch.object(runner, "create", return_value={}) as create, patch.object(runner, "verdict") as verdict:
                for route in ("runs", "runs/same-id/stages/s1/verdict"):
                    response = client.post("/api/v6/" + route, json={"expected_project": str(self.root)})
                    self.assertEqual(response.status_code, 409)
                create.assert_not_called()
                verdict.assert_not_called()
                for payload in ({"expected_project": str(other)}, {}):
                    client.post("/api/v6/runs", json=payload).raise_for_status()
                self.assertEqual(create.call_count, 2)

    def test_atlas_cross_project_month_paging_and_read_only_scope(self):
        import worktree_runner
        other = Path(self.temp.name) / "other"
        other.mkdir()
        worktree_runner.add_workspace_root(self.root, other)
        rows = []
        for i in range(53):
            native = i == 52
            rows.append((str(i), dumps(dict(agent="codex", model="example",
                         record_origin="codex-native-jsonl" if native else "instrumented")),
                         "2026-01-31T20:00:00Z", dumps(dict(outcome="completed", observations=[
                         dict(metric="input_tokens", quality="actual", value=0)]))))
        with self.store.ledger.exchange.connect() as db:
            db.executemany("INSERT INTO call_records(id,metadata,recorded_at,result) VALUES (?,?,?,?)", rows)
        client, app = self.client()
        with client:
            endpoint = "/api/v6/usage/atlas"
            params = dict(month="2026-02")
            result = client.get(endpoint, params=params).json()
            project = next(p for p in result["projects"] if p["path"] == str(self.root))
            day, = project["days"]
            self.assertEqual((day["day"], day["calls"], day["input"], day["output"]), ("2026-02-01",52,0,None))
            annual = dict(month="2026-01", view="contributions", project=str(self.root), metric="input_tokens")
            measured, = client.get(endpoint, params=annual).json()["projects"][0]["days"]
            self.assertEqual((measured["day"], measured["value"], measured["measured"]), ("2026-02-01", 0, 52))
            hourly = dict(annual, view="hours", month="2026-02", day="2026-02-01", metric="output_tokens")
            unknown, = client.get(endpoint, params=hourly).json()["hours"]
            self.assertEqual((unknown["hour"], unknown["calls"], unknown["measured"], unknown["value"]), (4, 52, 0, None))
            self.assertEqual(client.get(endpoint,params=dict(params, project=str(self.root), day="2026-02-01", hour=3)).json()["calls"], [])
            self.assertEqual(result["calls"], [])
            detail = client.get(endpoint, params=dict(params, project=str(self.root), offset=50)).json()
            self.assertEqual(len(detail["calls"]), 2)
            native = client.get(endpoint, params=dict(params, project=str(self.root), source="native")).json()
            self.assertEqual(len(native["calls"]), 1)
            self.assertEqual(client.get(endpoint, params=dict(params,project=str(other))).json()["calls"], [])
            self.assertFalse((other / ".workbench-connector").exists())
            self.assertEqual(client.get(endpoint, params=dict(params,project=str(other.parent))).status_code, 400)
            self.assertEqual(app.state.service.active_project, self.root)

    def test_submission_replay_is_project_local_and_never_restarts(self):
        manager = self.manager()
        body = dict(stages=[stage()], isolate_worktree=False, submission_id="a"*32)
        with patch.object(manager, "start") as start:
            first = manager.create(body)
            self.assertEqual(manager.create(body), first)
            with self.assertRaises(ValueError):
                manager.create(dict(body, title="changed"))
            self.assertEqual(start.call_count, 1)
            second = manager.create(dict(body, submission_id="b"*32))
            self.assertNotEqual(first["run_id"], second["run_id"])
            self.assertEqual(start.call_count, 2)

    def test_queue_summary_and_project_bound_detail(self):
        run = self.store.create_run(dict(stages=[stage(), stage("s2", "s1")], auto_start=False))
        rid = run["run_id"]
        self.store.mutate_run(rid, lambda r: r["stages"][0].update(output="private output", stderr="log"))
        client, app = self.client()
        with client:
            for endpoint in ("bootstrap", "runs"):
                base = "/api/v6/" + endpoint
                lite = client.get(base + "?view=summary").json()["runs"][0]
                self.assertTrue(lite["summary"])
                self.assertEqual(lite["stages"][1]["depends_on"], "s1")
                for key in ("prompt", "output", "stderr", "attempt_history", "input_audit"):
                    self.assertNotIn(key, lite["stages"][0])
                self.assertEqual(client.get(base).json()["runs"][0]["stages"][0]["output"], "private output")
            path = f"/api/v6/runs/{rid}/detail"
            self.assertEqual(client.get(path, params={"project":"wrong"}).status_code, 409)
            self.assertEqual(client.get(path, params={"project":str(self.root)}).json()["run"], self.store.get_run(rid))

    def test_bootstrap_nonce_origin_and_static_injection(self):
        dist = Path(self.temp.name) / "dist"
        dist.mkdir()
        (dist / "index.html").write_text("<html><head></head><body>app</body></html>", encoding="utf-8")
        (dist / "app.js").write_text("console.log('v6')", encoding="utf-8")
        client, app = self.client(dist_dir=dist)
        with client:
            store = app.state.service.context()["store"]
            store.archive.capture("归档样例")
            expected = store.memory_query()
            with patch.object(store, "memory_query", side_effect=AssertionError("full memory read")):
                result = client.get("/api/v6/bootstrap")
            self.assertEqual(result.status_code, 200)
            data = result.json()
            self.assertEqual(data["memory_counts"], expected["counts"])
            self.assertEqual(data["context_status"], json.loads(json.dumps(expected["context_status"])))
            self.assertTrue(data["ok"])
            for key in ("active_project", "projects", "hosts", "pool", "runs", "worktrees", "memory_counts", "context_status"):
                self.assertIn(key, data)
            self.assertEqual(data["context_status"]["token_quality"], "unknown")
            client.headers.pop("X-WB-Nonce")
            self.assertEqual(client.get("/api/v6/bootstrap").status_code, 403)
            self.assertEqual(client.post("/api/v6/memory/mutate", json=dict(action="propose", text="x")).status_code, 403)
            self.assertEqual(client.get("/").status_code, 403)
            page = client.get("/?nonce=" + app.state.auth_nonce)
            self.assertIn("window.__WB_BOOTSTRAP__", page.text)
            self.assertEqual(client.get("/app.js").status_code, 200)
            self.assertEqual(client.get("/api/v6/bootstrap").status_code, 403)
            self.assertEqual(client.get("/api/v6/bootstrap?nonce=" + app.state.auth_nonce).status_code, 200)
            self.assertEqual(client.get("/api/v6/bootstrap?nonce=" + app.state.auth_nonce,
                                       headers={"Origin": "https://outside.invalid"}).status_code, 403)
            self.assertEqual(client.get("/api/v6/bootstrap?nonce=" + app.state.auth_nonce,
                                       headers={"Host": "outside.invalid"}).status_code, 403)

    def test_single_and_three_stage_dag_stream_and_unique_ledger(self):
        order = []
        def execute(selection, cwd, prompt, emit, cancel_event, **kwargs):
            order.append(prompt)
            return fake_runner(selection, cwd, prompt, emit, cancel_event, **kwargs)
        manager = self.manager(execute)
        one, two = manager.bus.subscribe(), manager.bus.subscribe()
        run = manager.create(dict(stages=[stage()], isolate_worktree=False))
        run = manager.wait(run["run_id"])
        self.assertEqual(run["state"], "submitted")
        self.assertEqual(run["stages"][0]["usage"]["quality"], "actual")
        a, b = [], []
        while not one.empty():
            a.append(one.get())
        while not two.empty():
            b.append(two.get())
        self.assertEqual(a, b)
        self.assertEqual({e["data"]["stream"] for e in a if e["event"] == "run_chunk"},
                         {"stdout", "stderr", "thinking", "tool"})
        dag = manager.create(dict(stages=[stage("s3", ["s1", "s2"]), stage("s1"), stage("s2", "s1")],
                                  isolate_worktree=False))
        dag = manager.wait(dag["run_id"])
        self.assertEqual(dag["state"], "submitted")
        self.assertEqual({s["stage_id"]: s["state"] for s in dag["stages"]},
                         {"s1": "submitted", "s2": "waiting", "s3": "waiting"})
        with self.assertRaises(ValueError):
            manager.start(dag["run_id"], "s2")
        for sid in ("s1", "s2"):
            manager.verdict(dag["run_id"], sid, dict(action="accept"))
            dag = manager.wait(dag["run_id"])
        self.assertEqual(manager._stage(dag, "s3")["state"], "submitted")
        manager.verdict(dag["run_id"], "s3", dict(action="accept"))
        self.assertEqual(self.store.get_run(dag["run_id"])["state"], "accepted")
        self.assertEqual([p.splitlines()[0] for p in order], ["完成 s1", "完成 s1", "完成 s2", "完成 s3"])
        self.assertIn("handoff_sha256", order[-1])
        self.assertEqual(len(self.store.ledger.export()["calls"]), 4)
        with self.assertRaises(ValueError):
            manager.start(dag["run_id"], "s1")

    def test_unreadable_artifact_retains_applied_config_and_dispatch_evidence(self):
        manager = self.manager()
        with patch.object(manager, "diff", side_effect=PermissionError(13, "permission denied", "proof.txt")):
            run = manager.create(dict(stages=[stage()], isolate_worktree=False))
            run = manager.wait(run["run_id"])
        item = run["stages"][0]
        self.assertEqual(item["state"], "pending_recovery")
        self.assertTrue(item["call_id"])
        self.assertTrue(item["applied_config"]["model"])
        self.assertEqual(item["input_audit"]["rules"][0]["directory"], ".")
        self.assertEqual(item["handoff_sha256"], "")
        self.assertIn("proof.txt", item["error"])
        self.assertEqual(len(self.store.ledger.export()["calls"]), 1)

    def test_rejected_upstream_never_unlocks_downstream(self):
        manager = self.manager()
        run = manager.create(dict(stages=[stage(), stage("s2", "s1")], isolate_worktree=False))
        manager.wait(run["run_id"])
        run = manager.verdict(run["run_id"], "s1", dict(action="reject"))
        self.assertEqual(run["state"], "rejected")
        with self.assertRaisesRegex(ValueError, "不能取消"):
            manager.cancel(run["run_id"])
        self.assertEqual(self.store.get_run(run["run_id"])["state"], "rejected")
        self.assertEqual(run["stages"][1]["state"], "waiting")
        with self.assertRaises(ValueError):
            manager.start(run["run_id"], "s2")
        self.assertEqual(len(self.store.ledger.export()["calls"]), 1)

    def test_bounded_subscribers_replay_and_independent_snapshot(self):
        bus = EventBus(history_size=8)
        fast, stalled = bus.subscribe(), bus.subscribe()
        for number in range(3000):
            message = bus.publish("run_chunk", dict(text=str(number)))
            self.assertEqual(fast.get_nowait(), message)
        self.assertLessEqual(stalled.qsize(), 8)
        self.assertEqual(stalled.get_nowait()["event"], "stream_reset")
        recent = bus.subscribe("2998")
        self.assertEqual([recent.get_nowait()["id"] for _ in range(2)], ["2999", "3000"])
        terminal = TerminalManager(self.root, bus)
        snapshot = dict(runs=self.store.list_runs(), terminal=terminal.status("default"))

        class Request:
            headers = {"last-event-id": "1"}

            async def is_disconnected(self):
                return False

        async def recover():
            snapshots = []
            def snapshot_during_publication():
                snapshots.append(True)
                if len(snapshots) == 1:
                    bus.publish("run_updated", {"run": {"state": "submitted"}})
                bus.publish("run_chunk", {"text": "before the cut"})
                return snapshot
            stream = bus.events(Request(), snapshot_during_publication)
            self.assertEqual((await anext(stream))["event"], "ping")
            item = await anext(stream)
            self.assertEqual((item["event"], item["id"]), ("stream_reset", "3003"))
            self.assertEqual(len(snapshots), 2)
            self.assertEqual(json.loads(item["data"]), snapshot)
            bus.publish("terminal_exit", dict(session_id="default", exit_code=0))
            self.assertEqual((await anext(stream))["event"], "terminal_exit")
            await stream.aclose()

        asyncio.run(recover())
        self.assertEqual(bus.clients, {fast, stalled, recent})
        self.assertFalse(snapshot["terminal"]["running"])

    def test_project_events_and_terminal_sessions_are_isolated(self):
        other = Path(self.temp.name) / "other"
        other.mkdir()
        client, app = self.client()
        with client:
            service = app.state.service
            first = service.context()
            first_events = first["bus"].subscribe()
            client.post("/api/v6/projects/select", json=dict(path=str(other))).raise_for_status()
            client.headers["X-WB-Project-Epoch"] = str(client.get("/api/v6/bootstrap").json()["project_epoch"])
            second = service.context()
            second_events = second["bus"].subscribe()
            self.assertIsNot(first["bus"], second["bus"])
            self.assertIsNot(first["terminal"], second["terminal"])
            run = first["runs"].create(dict(stages=[stage()], isolate_worktree=False))
            first["runs"].wait(run["run_id"])
            self.assertFalse(first_events.empty())
            self.assertTrue(second_events.empty())
            self.assertEqual(client.get("/api/v6/runs").json()["runs"], [])
            second["bus"].publish("terminal_exit", dict(session_id="default", exit_code=0))
            self.assertEqual(second_events.get_nowait()["event"], "terminal_exit")

    def test_rework_preserves_worktree_history_feedback_and_accepted_upstream(self):
        self.init_git()
        seen = []
        def execute(selection, cwd, prompt, emit, cancel_event, **kwargs):
            seen.append((cwd, prompt))
            (cwd / "result.txt").write_text(f"version {len(seen)}\n", encoding="utf-8")
            return fake_runner(selection, cwd, prompt, emit, cancel_event, **kwargs)
        manager = self.manager(execute)
        run = manager.create(dict(stages=[stage(), stage("s2", "s1"), stage("s3", "s2")]))
        rid = run["run_id"]
        manager.wait(rid)
        manager.verdict(rid, "s1", dict(action="accept"))
        previous = manager.wait(rid)
        manager.verdict(rid, "s2", dict(action="reject", notes="补充边界条件"))
        manager.recover(rid, "s2", dict(action="retry", expected_attempt=1, notes="补上空输入验证"))
        run = manager.wait(rid)
        second = manager._stage(run, "s2")
        self.assertEqual([s["state"] for s in run["stages"]], ["accepted", "submitted", "waiting"])
        self.assertEqual(second["attempt"], 2)
        old = second["attempt_history"][0]
        self.assertEqual(old["state"], "rejected")
        self.assertEqual(old["call_id"], previous["stages"][1]["call_id"])
        self.assertEqual(old["verdict_notes"], "补充边界条件")
        self.assertIn("补充边界条件", seen[-1][1])
        self.assertIn("补上空输入验证", seen[-1][1])
        self.assertEqual(len({cwd for cwd, _ in seen}), 1)
        self.assertEqual(len(self.store.ledger.export()["calls"]), 3)
        self.assertFalse((self.root / "result.txt").exists())
        persisted = V6Store(self.root, hosts_override=HOSTS).get_run(rid)
        self.assertEqual(persisted["stages"][1]["attempt_history"], second["attempt_history"])
        manager.verdict(rid, "s2", dict(action="accept"))
        self.assertEqual(manager.wait(rid)["stages"][2]["state"], "submitted")

    def test_retry_config_validates_before_replacing_stage(self):
        calls = []
        def execute(selection, *args, **kwargs):
            calls.append(selection)
            return dict(ok=False, output="", error="retry fixture")
        manager = self.manager(execute)
        rid = manager.create(dict(stages=[stage()], isolate_worktree=False, allow_failover=False))["run_id"]
        manager.wait(rid)
        config = dict(host="codex", model="gpt-6-astra", effort="low")
        data = dict(action="retry", notes="resume", expected_attempt=1, retry_config=config)
        for override in (None, {}, dict(config, effort="bad"), dict(config, model="missing"), dict(config, extra=True)):
            with self.assertRaises(ValueError):
                manager.recover(rid, "s1", dict(data, retry_config=override))
        with self.assertRaises(ValueError):
            manager.recover(rid, "s1", dict(data, action="submit"))
        self.assertEqual(len(calls), 1)
        manager.recover(rid, "s1", data)
        result = manager.wait(rid)["stages"][0]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[-1]["effort"], "low")
        self.assertEqual(result["attempt_history"][0]["requested_config"]["effort"], "high")
        self.assertEqual(result["recovery_log"][-1]["retry_config"], config)

    def test_retry_rejects_inflight_and_stale_attempt_without_extra_calls(self):
        started, release = threading.Event(), threading.Event()
        calls = []
        def execute(*args, **kwargs):
            calls.append(True)
            if len(calls) == 2:
                started.set()
                release.wait(5)
            return dict(ok=False, output="partial", error="fixture failure")
        manager = self.manager(execute)
        rid = manager.create(dict(stages=[stage()], isolate_worktree=False, allow_failover=False))["run_id"]
        manager.wait(rid)
        data = dict(action="retry", expected_attempt=1, notes="修复后重试")
        manager.recover(rid, "s1", data)
        self.assertTrue(started.wait(5))
        try:
            with self.assertRaises(ValueError):
                manager.recover(rid, "s1", data)
        finally:
            release.set()
        self.assertEqual(manager.wait(rid)["stages"][0]["attempt"], 2)
        with self.assertRaisesRegex(ValueError, "轮次"):
            manager.recover(rid, "s1", data)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(self.store.ledger.export()["calls"]), 2)

    def test_unknown_result_recovery_checks_artifacts_without_replaying(self):
        calls = []
        def execute(*args, **kwargs):
            calls.append(True)
            kwargs["on_handoff"]()
            return dict(ok=False, output="connection lost", error="stream closed", result_unknown=True)
        manager = self.manager(execute)
        rid = manager.create(dict(stages=[stage(expected_artifacts=["proof.txt"])], isolate_worktree=False))["run_id"]
        manager.wait(rid)
        data = dict(action="submit", expected_attempt=1, notes="已核对文件与执行日志")
        with self.assertRaisesRegex(ValueError, "产物不存在"):
            manager.recover(rid, "s1", data)
        with self.assertRaises(ValueError):
            manager.recover(rid, "s1", dict(data, notes=""))
        self.assertEqual(self.store.get_run(rid)["state"], "pending_recovery")
        (self.root / "proof.txt").write_text("recovered evidence", encoding="utf-8")
        recovered = manager.recover(rid, "s1", data)
        self.assertEqual(recovered["state"], "submitted")
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(recovered["stages"][0]["recovery_log"]), 1)
        original = (self.root / "proof.txt").read_bytes()
        entry = recovered["stages"][0]["recovery_log"][0]
        self.assertEqual(entry["call_id"], recovered["stages"][0]["call_id"])
        self.assertEqual(entry["artifacts"]["proof.txt"], hashlib.sha256(original).hexdigest())
        (self.root / "proof.txt").write_text("different", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "产物已改变"):
            manager.verdict(rid, "s1", dict(action="accept"))
        (self.root / "proof.txt").write_bytes(original)
        self.assertEqual(manager.verdict(rid, "s1", dict(action="accept"))["state"], "accepted")

    def test_failed_call_may_submit_only_its_original_artifact(self):
        self.init_git()
        def execute(selection, cwd, prompt, emit, cancel_event, **kwargs):
            kwargs["on_handoff"]()
            (cwd / "proof.txt").write_bytes(b"original")
            return dict(ok=False, output="partial", error="connection closed")
        manager = self.manager(execute)
        spec = stage(expected_artifacts=["proof.txt"])
        rid = manager.create(dict(stages=[spec], allow_failover=False, isolate_worktree=True))["run_id"]
        run = manager.wait(rid)
        self.assertEqual(run["state"], "failed")
        proof = Path(run["worktree_path"]) / "proof.txt"
        data = dict(action="submit", expected_attempt=1, notes="核对已有文件")
        proof.write_bytes(b"replacement")
        with self.assertRaisesRegex(ValueError, "哈希不一致"):
            manager.recover(rid, "s1", data)
        proof.write_bytes(b"original")
        result = manager.recover(rid, "s1", data)
        self.assertEqual(result["state"], "submitted")
        self.assertEqual(result["stages"][0]["call_id"], run["stages"][0]["call_id"])

    def test_cancelled_before_dispatch_cannot_submit_an_existing_file(self):
        (self.root / "proof.txt").write_text("old file", encoding="utf-8")
        manager = self.manager()
        rid = manager.create(dict(stages=[stage(expected_artifacts=["proof.txt"]), stage("s2", "s1")],
                                  auto_start=False, isolate_worktree=False))["run_id"]
        stopped = manager.cancel(rid)
        self.assertEqual([s["interrupted_from"] for s in stopped["stages"]], ["ready", "waiting"])
        request = dict(action="submit", expected_attempt=1, notes="核对同名文件")
        with self.assertRaisesRegex(ValueError, "尚未执行"):
            manager.recover(rid, "s1", request)
        self.assertEqual(self.store.get_run(rid), stopped)
        self.assertEqual(self.store.ledger.export()["calls"], [])

        manager.recover(rid, "s1", dict(request, action="retry", notes="明确开始执行"))
        result = manager.wait(rid)
        self.assertEqual([s["state"] for s in result["stages"]], ["submitted", "waiting"])
        self.assertEqual(len(self.store.ledger.export()["calls"]), 1)
        result = manager.verdict(rid, "s1", dict(action="accept"))
        self.assertEqual([s["state"] for s in result["stages"]], ["accepted", "ready"])
        self.assertEqual(len(self.store.ledger.export()["calls"]), 1)

    def test_cancelled_run_recovers_stage_and_unstarted_dependents(self):
        started = threading.Event()
        calls = []
        def execute(selection, cwd, prompt, emit, cancel_event, **kwargs):
            calls.append(True)
            if len(calls) == 1:
                started.set()
                cancel_event.wait(5)
            return fake_runner(selection, cwd, prompt, emit, cancel_event, **kwargs)
        manager = self.manager(execute)
        rid = manager.create(dict(stages=[stage(), stage("s2", "s1")], isolate_worktree=False))["run_id"]
        self.assertTrue(started.wait(5))
        manager.cancel(rid)
        manager.wait(rid)
        with self.assertRaisesRegex(ValueError, "上游"):
            manager.recover(rid, "s2", dict(action="retry", expected_attempt=1, notes="继续"))
        manager.recover(rid, "s1", dict(action="retry", expected_attempt=1, notes="继续完成"))
        run = manager.wait(rid)
        self.assertEqual([s["state"] for s in run["stages"]], ["submitted", "waiting"])
        manager.verdict(rid, "s1", dict(action="accept"))
        self.assertEqual(manager.wait(rid)["stages"][1]["state"], "submitted")
        self.assertEqual(len(calls), 3)

    def test_recovery_rejects_closed_missing_workspace_and_completed_descendants(self):
        manager = self.manager()
        rid = manager.create(dict(stages=[stage(), stage("s2", "s1")], isolate_worktree=False))["run_id"]
        manager.wait(rid)
        manager.verdict(rid, "s1", dict(action="reject"))
        data = dict(action="retry", expected_attempt=1, notes="重做")
        self.store.mutate_run(rid, lambda r: r.update(worktree_closed=True))
        with self.assertRaisesRegex(ValueError, "已关闭"):
            manager.recover(rid, "s1", data)
        self.store.mutate_run(rid, lambda r: r.update(worktree_closed=False, worktree_path=str(self.root / "missing")))
        with self.assertRaisesRegex(ValueError, "不存在"):
            manager.recover(rid, "s1", data)
        self.store.mutate_run(rid, lambda r: (r.update(worktree_path=""), r["stages"][1].update(state="accepted")))
        with self.assertRaisesRegex(ValueError, "下游"):
            manager.recover(rid, "s1", data)
        self.assertEqual(len(self.store.ledger.export()["calls"]), 1)

    def test_http_recovery_from_interrupted_review_and_cancelled_submission(self):
        client, app = self.client()
        with client:
            manager = app.state.service.context()["runs"]
            rid = client.post("/api/v6/runs", json=dict(stages=[stage()], isolate_worktree=False)).json()["run"]["run_id"]
            manager.wait(rid)
            store = manager.store
            store.mutate_run(rid, lambda r: r["stages"][0].update(state="reviewing"))
            recovered_manager = RunManager(store, runner_override=fake_runner)
            app.state.service.context()["runs"] = recovered_manager
            endpoint = f"/api/v6/runs/{rid}/stages/s1/recover"
            response = client.post(endpoint, json=dict(action="submit", expected_attempt=1, notes="复审中断，保留实现产物"))
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["run"]["state"], "submitted")
            self.assertEqual(len(store.ledger.export()["calls"]), 1)
            recovered_manager.cancel(rid)
            response = client.post(endpoint, json=dict(action="submit", expected_attempt=1, notes="恢复验收"))
            self.assertEqual(response.json()["run"]["state"], "submitted")
            self.assertEqual(len(store.ledger.export()["calls"]), 1)
            recovered_manager.verdict(rid, "s1", dict(action="reject"))
            self.assertEqual(client.post(endpoint, json=dict(action="submit", expected_attempt=1, notes="不能绕过退回")).status_code, 400)
            retry = client.post(endpoint, json=dict(action="retry", expected_attempt=1, notes="完成修正"))
            self.assertTrue(retry.json()["ok"], retry.text)
            self.assertEqual(recovered_manager.wait(rid)["stages"][0]["attempt"], 2)

    def test_dag_validation_and_atomic_concurrent_updates(self):
        with self.assertRaises(ValueError):
            self.store.create_run(dict(stages=[stage("a", "b"), stage("b", "a")]))
        with self.assertRaises(ValueError):
            self.store.create_run(dict(stages=[stage("a", "missing")]))
        run = self.store.create_run(dict(stages=[stage()], auto_start=False))
        errors = []
        def update():
            try:
                for _ in range(10):
                    self.store.mutate_run(run["run_id"], lambda r: r.update(counter=r.get("counter", 0) + 1))
            except Exception as exc:
                errors.append(exc)
        workers = [threading.Thread(target=update) for _ in range(4)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertEqual(errors, [])
        self.assertEqual(self.store.get_run(run["run_id"])["counter"], 40)
        with self.store.connect() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_model_sync_rollback_and_measured_limit(self):
        self.store.upsert_model(dict(id="cx-astra", host="codex", model="gpt-6-astra", enabled=True, priority=100))
        self.assertEqual(self.store.models.list_entries()[0]["native_model"], "gpt-6-astra")
        before = self.store.models.pool_file.read_bytes()
        with patch.object(self.store.cards, "upsert_card", side_effect=ValueError("模拟写入失败")):
            with self.assertRaises(ValueError):
                self.store.upsert_model(dict(id="cx-astra", host="codex", model="other", enabled=True))
        self.assertEqual(self.store.models.pool_file.read_bytes(), before)
        self.store.save_workflow(dict(enforce_model_call_limit=True, max_model_calls=1))
        self.assertTrue(self.store.gate(host="codex", model="gpt-6-astra")["allow"])
        manager = self.manager()
        run = manager.create(dict(stages=[stage()], isolate_worktree=False))
        manager.wait(run["run_id"])
        self.assertEqual(self.store.workflow()["today_calls_actual"], 1)
        self.assertEqual(self.store.workflow()["today_tokens_actual"], 20)
        self.assertFalse(self.store.gate(host="codex", model="gpt-6-astra")["allow"])
        self.assertTrue(self.store.gate(host="local", model="ds7b-fast:latest")["allow"])
        self.store.save_workflow(dict(enforce_model_call_limit=False))
        self.assertTrue(self.store.gate(host="codex", model="gpt-6-astra")["allow"])

    def test_usage_window_handles_original_native_offsets_at_midnight(self):
        ledger = self.store.ledger
        start = datetime.fromisoformat("2026-12-08T00:00:00+08:00")
        end = datetime.fromisoformat("2026-12-09T00:00:00+08:00")
        stamps = (("before", "2026-12-08T05:59:59.999999+14:00"),
                  ("first", "2026-12-07T06:00:00-10:00"),
                  ("last", "2026-12-09T05:59:59.999999+14:00"),
                  ("next", "2026-12-08T16:00:00Z"))
        with ledger.exchange.connect() as db:
            db.executemany("INSERT INTO call_records(id,metadata,recorded_at) VALUES(?, '{}', ?)", stamps)
        self.assertEqual({r["id"] for r in ledger.calls_between(start, end)}, {"first", "last"})

    def test_pool_reads_the_current_day_once(self):
        ledger = self.store.ledger
        with ledger.exchange.connect() as db:
            db.execute("INSERT INTO call_records(id,metadata,recorded_at) VALUES(?,?,?)",
                       ("old", "{}", "2000-01-01T00:00:00+00:00"))
        with patch.object(ledger, "calls_between", wraps=ledger.calls_between) as window, \
                patch.object(ledger, "export", side_effect=AssertionError("full ledger scan")):
            pool = self.store.pool()
        self.assertGreater(len(pool["entries"]), 1)
        self.assertEqual(pool["workflow"]["today_calls_actual"], 0)
        window.assert_called_once()

    def test_concurrent_dispatch_reservations_obey_actual_call_limit(self):
        self.store.save_workflow(dict(enforce_model_call_limit=True, max_model_calls=1))
        running, release = threading.Event(), threading.Event()
        def execute(selection, cwd, prompt, emit, cancel_event, **kwargs):
            running.set()
            release.wait(5)
            return fake_runner(selection, cwd, prompt, emit, cancel_event, **kwargs)
        manager = self.manager(execute)
        first = manager.create(dict(stages=[stage()], isolate_worktree=False))
        self.assertTrue(running.wait(5))
        second = manager.create(dict(stages=[stage()], isolate_worktree=False))
        rejected = manager.wait(second["run_id"])
        self.assertEqual(rejected["state"], "failed")
        self.assertEqual(self.store.workflow()["today_calls_actual"], 1)
        release.set()
        self.assertEqual(manager.wait(first["run_id"])["state"], "submitted")

    def test_projection_crash_recovery_and_seed_pool_candidates(self):
        before = self.store.cards.models_file.read_text(encoding="utf-8")
        self.store.set_value("pool_undo", {self.store.cards.models_file.name: before})
        self.store.cards.models_file.write_text("interrupted projection", encoding="utf-8")
        self.assertTrue(self.store.pool()["entries"])
        self.assertEqual(self.store.cards.models_file.read_text(encoding="utf-8"), before)
        self.assertIn("gpt-6-astra", [e["native_model"] for e in self.store.list_ordered_candidates()])
        self.store.upsert_model(dict(host="codex", model="gpt-6-astra", enabled=False))
        matching = [e for e in self.store.pool()["entries"] if e["host"] == "codex" and e["model"] == "gpt-6-astra"]
        self.assertEqual(len(matching), 1)
        self.assertFalse(matching[0]["dispatch_allowed"])

    def test_failover_records_every_physical_attempt_and_route(self):
        self.store.upsert_model(dict(id="first", host="codex", model="gpt-6-astra", enabled=True, priority=100))
        self.store.upsert_model(dict(id="second", host="opencode", model="other/model", enabled=True, priority=90))
        def execute(selection, cwd, prompt, emit, cancel_event, **kwargs):
            if selection["host"] == "codex":
                emit("stderr", "quota exceeded")
                return dict(ok=False, output="", error="quota exceeded", usage={})
            return fake_runner(selection, cwd, prompt, emit, cancel_event, **kwargs)
        manager = self.manager(execute)
        run = manager.create(dict(stages=[stage()], allow_failover=True, isolate_worktree=False))
        run = manager.wait(run["run_id"])
        self.assertEqual(run["state"], "submitted")
        actual = run["stages"][0]
        self.assertEqual(actual["applied_config"]["host"], "opencode")
        self.assertEqual(len(actual["failover_attempts"]), 2)
        calls = self.store.ledger.export()["calls"]
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(len(c["result"]["failover_attempts"]) == 2 for c in calls))
        from project_resources import invocation_page
        self.assertTrue(all(c["applied_model"] == c["model"] for c in invocation_page(self.store.ledger)["calls"]))
        from task_benefit import estimate
        summary = estimate(self.store, run["run_id"])
        self.assertEqual([(g["host"], g["model"], g["calls"], g["tokens"]) for g in summary["by_model"]],
                         [("codex", "gpt-6-astra", 1, None), ("opencode", "other/model", 1, 20)])
        self.assertIsNone(summary["tokens"])
        self.assertEqual(self.store.models.list_entries()[0]["quota_status"], "exhausted")
        calendar = self.store.usage_calendar(datetime.now(ZONE).year, datetime.now(ZONE).month)
        self.assertEqual(calendar["total_records"], 2)
        self.assertTrue(all(c["route"] for c in calendar["calls"]))

    def test_stage_activity_during_execution_and_idle_exit_guard(self):
        from v6_server import WorkbenchService
        started, release = threading.Event(), threading.Event()
        def delayed(*args, **kw):
            started.set()
            release.wait(10)
            return fake_runner(*args, **kw)
        service = WorkbenchService(self.root, runner_override=delayed, hosts_override=HOSTS)
        self.addCleanup(service.shutdown)
        self.addCleanup(release.set)
        manager = service.context()["runs"]
        run = manager.create(dict(title="Example",stages=[stage()],isolate_worktree=False))
        self.assertTrue(started.wait(5))
        self.assertFalse(service.prepare_exit())
        row, = service.activity_feed(tray=True)["activity"]
        self.assertEqual((row["task_title"],row["kind"],row["host"]), ("Example","stage","codex"))
        self.assertNotIn("prompt", row)
        release.set()
        self.assertEqual(manager.wait(run["run_id"])["state"],"submitted")
        self.assertEqual(service.activity_feed()["activity"],[])
        self.assertTrue(service.prepare_exit())
        with self.assertRaises(ValueError):
            service.dispatch("POST","terminal/exec",{},dict(command="Write-Output test"))

    def test_shutdown_probe_does_not_load_previous_outputs(self):
        from v6_server import WorkbenchService
        service = WorkbenchService(self.root, runner_override=fake_runner, hosts_override=HOSTS)
        self.addCleanup(service.shutdown)
        store = service.context()["store"]
        rid = store.create_run(dict(stages=[stage()]))["run_id"]
        with patch.object(store, "list_runs", side_effect=AssertionError("loaded all run payloads")):
            self.assertFalse(service.has_running())
            for status in ("running", "reviewing", "submitted"):
                store.mutate_run(rid, lambda r: r["stages"][0].update(state=status))
                self.assertEqual(service.has_running(), status != "submitted")

    def test_unknown_result_never_replays_and_restart_recovers(self):
        invoked = []
        def executor(selection, *args, **kwargs):
            invoked.append(selection)
            return dict(ok=False, output="", error="stream closed", result_unknown=True)
        manager = self.manager(executor)
        run = manager.create(dict(stages=[stage()], allow_failover=True, isolate_worktree=False))
        run = manager.wait(run["run_id"])
        self.assertEqual(run["state"], "pending_recovery")
        self.assertEqual(len(invoked), 1)
        other = self.store.create_run(dict(stages=[stage()], auto_start=False))
        self.store.mutate_run(other["run_id"], lambda r: r["stages"][0].update(state="running"))
        self.manager()
        self.assertEqual(self.store.get_run(other["run_id"])["state"], "pending_recovery")

    def test_plain_folder_requires_explicit_direct_execution(self):
        manager = self.manager()
        with self.assertRaisesRegex(ValueError, "关闭隔离"):
            manager.create(dict(stages=[stage()], isolate_worktree=True))
        self.assertEqual(self.store.list_runs(), [])
        run = manager.create(dict(stages=[stage()], isolate_worktree=False))
        self.assertEqual(manager.wait(run["run_id"])["state"], "submitted")

    def test_stale_review_and_retry_cleanup_after_merge(self):
        self.init_git()
        self.store.upsert_model(dict(host="opencode", model="review/model", enabled=True))
        def execute(selection, cwd, prompt, emit, cancel_event, **kwargs):
            if not kwargs.get("read_only"):
                (cwd / "sample.txt").write_bytes(b"first")
            return fake_runner(selection, cwd, prompt, emit, cancel_event, **kwargs)
        manager = self.manager(execute)
        run = manager.create(dict(stages=[stage(expected_artifacts=["sample.txt"])]))
        rid = run["run_id"]
        worktree = Path(manager.wait(rid)["worktree_path"])
        from v6_store import digest
        old = digest(manager.diff(rid)["files"])
        manager.auto_review(rid, "s1", dict(reviewer_host="opencode", reviewer_model="review/model"))
        manager.wait(rid)
        (worktree / "sample.txt").write_bytes(b"second")
        accept = dict(action="accept", expected_snapshot=old, merge_worktree=True)
        with self.assertRaisesRegex(ValueError, "复审后的文件已改变"):
            manager.verdict(rid, "s1", accept)
        self.assertTrue(self.store.get_run(rid)["stages"][0]["review"]["stale"])
        with self.assertRaisesRegex(ValueError, "刷新变更"):
            manager.verdict(rid, "s1", accept)
        self.assertFalse((self.root / "sample.txt").exists())
        self.git("worktree", "lock", str(worktree))
        accept["expected_snapshot"] = digest(manager.diff(rid)["files"])
        merged = manager.verdict(rid, "s1", accept)
        self.assertEqual(merged["state"], "accepted")
        self.assertTrue(merged["cleanup_pending"])
        self.assertTrue(merged["cleanup_error"])
        self.assertEqual(merged["worktree_path"], str(worktree))
        self.assertEqual((self.root / "sample.txt").read_bytes(), b"second")
        head = self.git("rev-parse", "HEAD")
        self.git("worktree", "unlock", str(worktree))
        self.assertTrue(manager.cleanup(rid)["worktree_closed"])
        self.assertFalse(manager.cleanup(rid)["cleanup_pending"])
        self.assertFalse(worktree.exists())
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def test_auto_worktree_diff_sha_review_and_explicit_merge(self):
        self.init_git()
        original_branch = self.git("branch", "--show-current")
        def execute(selection, cwd, prompt, emit, cancel_event, **kwargs):
            self.assertNotEqual(cwd, self.root)
            if not kwargs.get("read_only"):
                (cwd / "new.txt").write_text("隔离产物\n", encoding="utf-8", newline="\n")
                (cwd / "base.txt").write_text("baseline\n追加\n", encoding="utf-8", newline="\n")
            else:
                self.assertIn("隔离产物", prompt)
                self.assertIn("expected_artifacts", prompt)
            return fake_runner(selection, cwd, prompt, emit, cancel_event, **kwargs)
        self.store.upsert_model(dict(host="opencode", model="review/model", enabled=True))
        manager = self.manager(execute)
        run = manager.create(dict(stages=[stage(expected_artifacts=["new.txt"])], isolate_worktree=True))
        run = manager.wait(run["run_id"])
        self.assertEqual(run["state"], "submitted", run["stages"][0]["error"])
        self.assertFalse((self.root / "new.txt").exists())
        evidence = manager.diff(run["run_id"])
        self.assertIn("+隔离产物", evidence["diff"])
        new = next(f for f in evidence["files"] if f["path"] == "new.txt")
        self.assertEqual(new["sha256"], hashlib.sha256("隔离产物\n".encode()).hexdigest())
        with self.assertRaises(ValueError):
            manager.auto_review(run["run_id"], "s1", dict(reviewer_host="codex", reviewer_model="gpt-6-astra"))
        manager.auto_review(run["run_id"], "s1", dict(reviewer_host="opencode", reviewer_model="review/model"))
        reviewed = manager.wait(run["run_id"])
        self.assertEqual(reviewed["stages"][0]["state"], "submitted")
        self.assertEqual(reviewed["stages"][0]["review"]["verdict"], "accepted")
        self.assertEqual(len(reviewed["stages"][0]["review"]["evidence_sha256"]), 64)
        wt = Path(run["worktree_path"])
        accepted = manager.verdict(run["run_id"], "s1", dict(action="accept", merge_worktree=True))
        self.assertEqual(accepted["state"], "accepted")
        self.assertTrue((self.root / "new.txt").is_file())
        self.assertFalse(wt.exists())
        from artifact_acceptance import report
        audit = report(self.root, run["run_id"], "s1")
        self.assertTrue(audit["reference_matches"])
        self.assertTrue(audit["committed_files_match"])
        self.assertEqual(audit["committed_sha256"]["new.txt"], new["sha256"])
        self.assertEqual(self.git("branch", "--show-current"), original_branch)

    def test_chinese_multiword_memory_and_single_use_internal_grants(self):
        with self.assertRaises(PermissionError):
            self.store.memory_mutate(dict(action="propose", text="不能写入"))
        data = self.store.memory_mutate(dict(action="propose", kind="agreement",
                                             title="中文约定 Alpha", text="所有阶段必须独立复审"), authenticated=True)
        eid = data["entries"][0]["id"]
        from unittest.mock import patch
        with patch.object(self.store, "memory_query", wraps=self.store.memory_query) as read_snapshot:
            updated = self.store.memory_mutate(dict(action="confirm", entry_id=eid), authenticated=True)
            read_snapshot.assert_called_once_with()
        self.assertEqual(updated["entries"][0]["stage"], "active")
        with self.assertRaisesRegex(ValueError, "记忆条目不存在"):
            self.store.memory_mutate(dict(action="pin", entry_id="absent"), authenticated=True)
        found = self.store.memory_query(q="中文 ALPHA 独立")
        self.assertEqual(len(found["entries"]), 1)
        self.assertEqual(self.store.memory_query(q="中文 不存在")["entries"], [])
        self.store.memory_mutate(dict(action="update_settings", retention_days=60, version_control="none"), authenticated=True)
        grants = json.loads(self.store.memory.grants_path.read_text(encoding="utf-8"))
        self.assertTrue(all(g["used"] and g["ttl_seconds"] == 60 for g in grants.values()))
        self.assertEqual(self.store.memory_query()["settings"]["retention_days"], 60)
        block = self.store.archive.capture("纯中文 Alpha 目标：独立复审")
        self.assertEqual(self.store.memory_query(q="纯中文 alpha")["context_blocks"][0]["id"], block["id"])

    def test_context_7b_fallback_manual_scope_and_lossless_expand(self):
        first = self.store.archive.capture("目标：完成 V6。\n必须保留原文。\n待办：独立验收。", task_id="task-a")
        second = self.store.archive.capture("决定：使用 SQLite。\n风险：并发写入。", task_id="task-a")
        with patch("v6_runner.httpx.Client.post", side_effect=httpx.ConnectError("offline")):
            result = compress_context(self.store, dict(block_ids=[first["id"], second["id"]], auto_7b=True, task_id="task-a"))
        self.assertEqual(result["summary_origin"], "extractive_fallback")
        self.assertTrue(result["block"]["content"].startswith("[结构化摘录草稿]"))
        expanded = self.store.archive.expand(result["block"]["id"], recursive=True, task_id="task-a")
        self.assertEqual(len(expanded["sources"]), 2)
        self.assertIn("必须保留原文", expanded["sources"][0]["content"])
        with self.assertRaises(ValueError):
            compress_context(self.store, dict(block_ids=[first["id"]], summary="x", task_id="task-b"))
        manual = compress_context(self.store, dict(block_ids=[first["id"]], summary="手工摘要", auto_7b=True))
        self.assertEqual(manual["summary_origin"], "manual")

    def test_native_jsonl_incremental_dedup_privacy_and_timestamp(self):
        sessions = Path(self.temp.name) / "sessions"
        sessions.mkdir()
        logfile = sessions / "native.jsonl"
        timestamp = datetime.now(ZONE).replace(hour=9, minute=12, second=0).isoformat()
        def event(total, stamp=timestamp):
            return dict(timestamp=stamp, type="event_msg", payload=dict(type="token_count", info={
                "total_token_usage": dict(input_tokens=total, output_tokens=total // 2)}))
        rows = [dict(type="session_meta", payload=dict(id="fixture-session", cwd=str(self.root))),
                dict(type="turn_context", payload=dict(model="gpt-6-astra")),
                dict(type="response_item", payload=dict(content="PRIVATE_CONVERSATION_SENTINEL")),
                event(10), event(10)]
        logfile.write_text("\n".join(dumps(r) for r in rows) + "\n", encoding="utf-8")
        collector = NativeCollector(self.store, sessions_root=sessions, stats_runner=lambda p: dict(input_tokens=None))
        self.assertEqual(collector.collect()["imported_calls"], 1)
        self.assertEqual(collector.collect()["imported_calls"], 0)
        line = dumps(event(30, timestamp.replace("09:12", "10:12")))
        with logfile.open("a", encoding="utf-8") as stream:
            stream.write(line[:20])
        self.assertEqual(collector.collect_codex(), 0)
        with logfile.open("a", encoding="utf-8") as stream:
            stream.write(line[20:] + "\n")
        self.assertEqual(collector.collect_codex(), 1)
        calls = self.store.ledger.export()["calls"]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["metadata"]["record_origin"], "codex-native-jsonl")
        self.assertTrue(any(c["recorded_at"] == timestamp for c in calls))
        total = sum(o["value"] for c in calls for o in c["result"]["observations"] if o["metric"] == "input_tokens")
        self.assertEqual(total, 30)
        self.assertNotIn("PRIVATE_CONVERSATION_SENTINEL", dumps(calls))
        for file in (self.store.path, self.store.ledger.exchange.database):
            self.assertNotIn(b"PRIVATE_CONVERSATION_SENTINEL", file.read_bytes())
        wrong = sessions / "other.jsonl"
        wrong.write_text(dumps(dict(type="session_meta", payload=dict(id="other", cwd=str(sessions)))) + "\n" +
                         dumps(event(99)) + "\n", encoding="utf-8")
        self.assertEqual(collector.collect_codex(), 0)
        calendar = self.store.usage_calendar(datetime.now(ZONE).year, datetime.now(ZONE).month)
        self.assertEqual(calendar["total_records"], 2)
        self.assertEqual(sum(d["actual_total"] or 0 for d in calendar["days"]), 15)

    def test_codex_json_stream_arrives_before_process_exit_and_stderr(self):
        script = ("import json,sys,time\n"
                  "print(json.dumps({'type':'thread.started','thread_id':'native-own'}),flush=True)\n"
                  "print(json.dumps({'type':'item.completed','item':{'id':'a','type':'agent_message','text':'first'}}),flush=True)\n"
                  "print(json.dumps({'type':'error','message':'Reconnecting... 1/5'}),flush=True)\n"
                  "print('stderr-live',file=sys.stderr,flush=True)\n"
                  "time.sleep(.4)\n"
                  "print(json.dumps({'type':'turn.completed','usage':{'input_tokens':25,'output_tokens':5}}),flush=True)\n")
        real_spawn = _spawn
        captured, processes, identities = [], [], []
        def spawn(command, cwd, env=None):
            captured.extend(command)
            proc = real_spawn([sys.executable, "-u", "-c", script], cwd)
            processes.append(proc)
            return proc
        chunks = []
        def emit(stream, text):
            chunks.append((stream, text, processes[0].poll()))
        with patch("v6_runner.shutil.which", return_value="codex.cmd"), patch("v6_runner._spawn", side_effect=spawn):
            result = StreamingExecutor()(dict(host="codex", model="fixture", effort="high"), self.root, "目标", emit,
                                         threading.Event(), read_only=True, on_native_session=identities.append)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["usage"]["input_tokens"], 25)
        self.assertIn("read-only", captured)
        self.assertIn("--json", captured)
        self.assertIn("mcp_servers={}", captured)
        self.assertEqual(identities, ["native-own"])
        self.assertTrue(any(s == "stdout" and status is None for s, text, status in chunks))
        self.assertTrue(any(s == "stderr" and "stderr-live" in text for s, text, status in chunks))

    def test_opencode_stream_preserves_stderr_and_unknown_is_not_zero(self):
        script = ("import json,sys\n"
                  "print(json.dumps({'type':'text','part':{'text':'result'}}),flush=True)\n"
                  "print('native diagnostic',file=sys.stderr,flush=True)\n")
        real_spawn = _spawn
        captured = []
        def spawn(cmd, cwd, env=None):
            captured.extend(cmd)
            return real_spawn([sys.executable, "-u", "-c", script], cwd)
        with patch("v6_runner.stage_executors.resolve_opencode_cli", return_value="opencode"), patch(
                "v6_runner._spawn", side_effect=spawn):
            result = StreamingExecutor()(dict(host="opencode", model="x/y", effort="high"), self.root, "goal",
                                         lambda *a: None, threading.Event())
        self.assertTrue(result["ok"])
        self.assertIn("native diagnostic", result["stderr"])
        self.assertIsNone(result["usage"]["output_tokens"])
        self.assertIn("x/y#high", captured)
        self.assertNotIn("--variant", captured)

    def test_gemini_and_workbuddy_keep_single_ledger_ownership(self):
        self.store.upsert_model(dict(host="gemini", model="fixture-gemini", default_effort="default", enabled=True))
        self.store.upsert_model(dict(host="workbuddy", model="fixture-wb", default_effort="high", enabled=True))
        manager = self.manager()
        for host, model, effort in (("gemini", "fixture-gemini", "default"), ("workbuddy", "fixture-wb", "high")):
            run = manager.create(dict(stages=[stage(host=host, model=model, effort=effort)], isolate_worktree=False))
            self.assertEqual(manager.wait(run["run_id"])["state"], "submitted")
        calls = self.store.ledger.export()["calls"]
        self.assertEqual(len(calls), 2)
        self.assertEqual({c["metadata"]["agent"] for c in calls}, {"gemini", "workbuddy"})

    def test_opencode_stats_nested_native_summary_and_no_fake_calls(self):
        collector = NativeCollector(self.store, sessions_root=Path(self.temp.name) / "absent",
            stats_runner=lambda p: dict(tokens=dict(input=100, output=30, reasoning=12), sessions=2))
        result = collector.collect()
        self.assertEqual(result["imported_calls"], 0)
        summary = self.store.get_value("opencode_stats")
        self.assertEqual(summary["counters"]["input_tokens"], 100)
        self.assertEqual(summary["quality"], "actual")
        self.assertEqual(self.store.ledger.export()["calls"], [])

    def test_cancel_blocks_late_completion(self):
        started = threading.Event()
        def blocking(selection, cwd, prompt, emit, cancel_event, **kwargs):
            started.set()
            cancel_event.wait(5)
            return dict(ok=True, output="late")
        manager = self.manager(blocking)
        run = manager.create(dict(stages=[stage(), stage("s2", "s1")], isolate_worktree=False))
        self.assertTrue(started.wait(5))
        manager.cancel(run["run_id"])
        result = manager.wait(run["run_id"])
        self.assertEqual(result["state"], "cancelled")
        self.assertTrue(all(s["state"] == "cancelled" for s in result["stages"]))
        self.assertEqual(self.store.ledger.export()["calls"][0]["result"]["outcome"], "interrupted")

    @unittest.skipUnless(os.name == "nt" or shutil.which("pwsh") or shutil.which("powershell.exe"),
                         "real PowerShell session requires pwsh")
    def test_real_terminal_stdout_stderr_cwd_and_process_tree_kill(self):
        terminal = TerminalManager(self.root)
        self.managers.append(terminal)
        (self.root / "child").mkdir()
        messages = terminal.bus.subscribe()
        terminal.execute("default", "Set-Location child; Write-Output '真实输出'; [Console]::Error.WriteLine('真实错误')")
        result = terminal.wait("default")
        self.assertEqual(Path(result["cwd"]), self.root / "child")
        events = []
        while not messages.empty():
            events.append(messages.get())
        self.assertTrue(any(e["event"] == "terminal_chunk" and "真实输出" in e["data"]["text"] for e in events))
        self.assertTrue(any(e["event"] == "terminal_chunk" and e["data"]["stream"] == "stderr" for e in events))
        self.assertFalse(any("#< CLIXML" in e["data"].get("text", "") for e in events))
        self.assertEqual(events[0]["event"], "terminal_started")
        self.assertEqual(events[-1]["event"], "terminal_exit")
        self.assertEqual(events[-1]["data"]["exit_code"], 0)
        terminal.execute("default", "Write-Output (Get-Location).Path; Start-Sleep -Seconds 30")
        terminal.kill("default")
        terminal.wait("default", timeout=5)
        self.assertIsNotNone(terminal.sessions["default"]["proc"].poll())

    def test_palette_extends_without_reassigning_models(self):
        first = self.store.usage_model_slots(["beta", "gamma"])
        extended = self.store.usage_model_slots(["alpha", "gamma", "beta"])
        self.assertEqual({key: extended[key] for key in first}, first)
        self.assertEqual(len(set(extended.values())), 3)
        self.assertEqual(self.store.usage_model_slots(["gamma"]), {"gamma": first["gamma"]})

    def test_private_desktop_note_requires_explicit_project_promotion(self):
        client, _ = self.client()
        private = "/api/v6/memory/private"
        params = dict(project=str(self.root), client="codex")
        with client, patch.dict("os.environ", WORKBENCH_MEMORY_HOME=self.temp.name):
            note = client.post(private, json=dict(params, action="note", title="draft", body="local")).json()
            source_id = note["entry_id"]
            self.assertEqual(len(client.get(private, params=params).json()["entries"]), 1)
            self.assertEqual(client.get(private, params=dict(params, client="other")).json()["entries"], [])
            self.assertEqual(client.get("/api/v6/memory").json()["entries"], [])
            promote = dict(params, action="propose-project", entry_id=source_id)
            target = client.post(private, json=promote).json()["entry_id"]
            self.assertEqual(client.post(private, json=promote).json()["entry_id"], target)
            entry, = client.get("/api/v6/memory").json()["entries"]
            self.assertEqual((entry["stage"], entry["title"]), ("candidate", "draft"))
            self.assertFalse(client.post(private, json=dict(promote, project=str(self.root.parent))).json()["ok"])

    def test_scoped_sharing_only_delivers_selected_entries(self):
        site = self.root / "sample-app"
        sibling = self.root / "other-project"
        site.mkdir()
        sibling.mkdir()
        client, _ = self.client()
        api = "/api/v6/"
        with client, patch.dict("os.environ", WORKBENCH_MEMORY_HOME=self.temp.name):
            def post(route, **body):
                return client.post(api + route, json=body).json()

            def scan(scope):
                return client.get(api + "memory/scan-pool", params=dict(scope=scope)).json()["tree"]["children"]

            def select(path):
                selection = post("projects/select", path=str(path))
                self.assertTrue(selection["ok"])
                client.headers["X-WB-Project-Epoch"] = str(selection["project_epoch"])

            for title in ("private", "rubric", "common"):
                entries = post("memory/mutate", project=str(self.root), action="propose", kind="fact", title=title, text=title)["entries"]
            ids = {e["title"]: e["id"] for e in entries}
            self.assertTrue(post("memory/share", project=str(self.root), entry_id=ids["rubric"],
                                 scope="child", child=site.name)["ok"])
            self.assertTrue(post("memory/share", project=str(self.root), entry_id=ids["common"], scope="public")["ok"])
            select(site)
            self.assertEqual([e["title"] for e in scan("parent")], ["rubric"])
            self.assertEqual(client.get(api + "memory").json()["entries"], [])
            for scope, title in (("parent", "rubric"), ("public", "common")):
                item, = scan(scope)
                self.assertEqual(item["title"], title)
                self.assertEqual(post("memory/import-pool", project=str(site), scope=scope, paths=[item["path"]])["imported"], 1)
            entries = client.get(api + "memory").json()["entries"]
            self.assertEqual({e["pool_source"]["scope"] for e in entries}, {"parent", "public"})
            imported = next(e for e in entries if e["title"] == "rubric")
            post("memory/mutate", project=str(site), action="confirm", entry_id=imported["id"])
            args = dict(project=str(site), entry_id=imported["id"])
            block_id = post("memory/task-context", **args)["block_id"]
            self.assertEqual(post("memory/task-context", **args)["block_id"], block_id)
            self.assertIn("rubric", client.get(api + "context/expand", params=dict(block_id=block_id)).json()["expanded"]["content"])
            select(sibling)
            self.assertFalse(client.get(api + "context/expand", params=dict(block_id=block_id)).json()["ok"])
            self.assertEqual(scan("parent"), [])
            self.assertFalse(post("memory/import-pool", pool_dir=str(self.root / ".workbench-family" / site.name),
                                  paths=[ids["rubric"] + ".json"])["ok"])
            self.assertFalse(post("memory/import-pool", project=str(site), scope="public", paths=[])["ok"])
            self.assertEqual(client.get(api + "memory").json()["entries"], [])
            self.assertEqual([e["title"] for e in scan("public")], ["common"])

    def test_api_remaining_routes_project_dialog_feedback_and_pool_import(self):
        selected = Path(self.temp.name) / "another"
        selected.mkdir()
        client, app = self.client(pick_directory=lambda: str(selected), stats_runner=lambda p: {},
                                  sessions_root=Path(self.temp.name) / "absent")
        with client:
            for endpoint in ("files/tree", "memory", "handoff", "runs", "usage/calendar?year=2026&month=12"):
                self.assertTrue(client.get("/api/v6/" + endpoint).json()["ok"], endpoint)
            (self.root / "view.txt").write_text("可读文件", encoding="utf-8")
            self.assertEqual(client.get("/api/v6/files/read?path=view.txt").json()["content"], "可读文件")
            self.assertFalse(client.get("/api/v6/files/read?path=../escape").json()["ok"])
            response = client.post("/api/v6/memory/canvas", json={"layout": dict(version=1, nodes=[], edges=[])}).json()
            self.assertTrue(response["ok"])
            pool = self.root / ".workbench-shared-pool"
            pool.mkdir()
            (pool / "entry.md").write_text("# 共享知识\n安全导入正文", encoding="utf-8")
            self.assertTrue(client.get("/api/v6/memory/scan-pool", params={"pool_dir": str(pool)}).json()["ok"])
            self.assertEqual(client.post("/api/v6/memory/import-pool", json=dict(pool_dir=str(pool), paths=["entry.md"])).json()["imported"], 1)
            captured = client.post("/api/v6/context/capture", json=dict(content="正文", source_label="测试")).json()["block"]
            compressed = client.post("/api/v6/context/compress", json=dict(block_ids=[captured["id"]], summary="摘要")).json()
            self.assertEqual(compressed["summary_origin"], "manual")
            self.assertTrue(client.get("/api/v6/context/expand", params={"block_id": compressed["block"]["id"]}).json()["ok"])
            created = client.post("/api/v6/feedback", json=dict(action="create", title="反馈", detail="回归检查")).json()["items"][0]
            self.assertTrue(client.post("/api/v6/feedback", json=dict(action="update", id=created["id"], state="resolved", note="已验证")).json()["ok"])
            self.assertTrue(client.post("/api/v6/usage/collect-native", json={}).json()["ok"])
            response = client.post("/api/v6/projects/select", json=dict(pick_dialog=True)).json()
            self.assertEqual(response["active_project"]["path"], str(selected))
            client.headers["X-WB-Project-Epoch"] = str(response["project_epoch"])
            self.assertTrue(client.post("/api/v6/projects/remove", json=dict(path=str(selected))).json()["ok"])
            self.assertEqual(client.get("/api/v6/bootstrap").json()["active_project"]["path"], str(self.root))
            client.headers["X-WB-Project-Epoch"] = str(client.get("/api/v6/bootstrap").json()["project_epoch"])
            app.state.service.pick_directory = lambda: ""
            self.assertTrue(client.post("/api/v6/projects/select", json=dict(pick_dialog=True)).json()["cancelled"])

    @unittest.skipUnless(sys.platform == "win32", "IOCP socket cleanup")
    def test_peer_reset_during_close_releases_accepted_socket(self):
        import ctypes
        import socket

        handle = ServerHandle(self.root, hosts_override=HOSTS).start()
        self.managers.append(handle)
        deadline = time.monotonic() + 5
        while not handle.server.started and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(handle.server.started)
        server = handle.server.servers[0]
        loop = server.get_loop()
        reset = threading.Event()
        accepted = []
        shutdown = socket.socket.shutdown

        def reset_once(sock, how):
            if how == socket.SHUT_RDWR and not reset.is_set() and sock.getsockname()[1] == handle.port:
                accepted.append(sock)
                reset.set()
                raise ctypes.WinError(10054)
            return shutdown(sock, how)

        async def active_connections():
            return server._active_count

        # A browser reset can arrive between connection_lost() and shutdown().
        # Hold the accepted socket so garbage collection cannot fake a clean close.
        with httpx.Client(base_url=f"http://127.0.0.1:{handle.port}", trust_env=False, timeout=5) as client:
            with patch.object(socket.socket, "shutdown", reset_once):
                self.assertEqual(client.get("/api/v6/bootstrap", headers={"Connection": "close"}).status_code, 403)
                self.assertTrue(reset.wait(3))
                count = asyncio.run_coroutine_threadsafe(active_connections(), loop).result(timeout=3)
            self.assertEqual((accepted[0].fileno(), count), (-1, 0))
            self.assertEqual(client.get("/api/v6/bootstrap", headers={"X-WB-Nonce": handle.auth_nonce}).status_code, 200)
        handle.stop()
        self.assertFalse(handle.thread.is_alive())

    @unittest.skipUnless(sys.platform == "win32", "IOCP socket cleanup")
    def test_desktop_socket_reports_half_close_and_other_shutdown_errors(self):
        import ctypes
        import socket
        from windows_http_loop import _AcceptedSocket

        with _AcceptedSocket() as sock:
            for how, code in ((socket.SHUT_WR, 10054), (socket.SHUT_RDWR, 10038)):
                with self.subTest(how=how, code=code):
                    error = ctypes.WinError(code)
                    with patch.object(socket.socket, "shutdown", side_effect=error):
                        with self.assertRaises(OSError) as raised:
                            sock.shutdown(how)
                    self.assertIs(raised.exception, error)

    def test_live_http_sse_and_clean_server_shutdown(self):
        server = ServerHandle(self.root, runner_override=fake_runner, hosts_override=HOSTS).start()
        self.managers.append(server)
        deadline = time.monotonic() + 5
        while not server.server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        base = f"http://127.0.0.1:{server.port}"
        with httpx.Client(base_url=base, timeout=5, trust_env=False) as client:
            self.assertEqual(client.get("/api/v6/bootstrap").status_code, 403)
            with client.stream("GET", "/api/v6/events", params=dict(nonce=server.auth_nonce)) as response:
                self.assertEqual(response.status_code, 200)
                self.assertIn("text/event-stream", response.headers["content-type"])
                lines = response.iter_lines()
                self.assertEqual(next(lines), "event: ping")
                server.app.state.service.bus.publish("terminal_exit", dict(session_id="fixture", exit_code=0, cwd=str(self.root)))
                received = []
                for line in lines:
                    received.append(line)
                    if line.startswith("data:") and '"fixture"' in line:
                        break
                self.assertIn("event: terminal_exit", received)
                # Closing a desktop window must also close its live SSE stream.
                server.stop()
                self.assertFalse(server.thread.is_alive())
        server.stop()
        self.assertFalse(server.thread.is_alive())
        self.managers.remove(server)

    def test_server_initializes_without_console_streams(self):
        script = (
            "import sys\n"
            f"sys.path.insert(0, {str(CORE)!r})\n"
            "from v6_server import ServerHandle\n"
            "sys.stdout = sys.stderr = None\n"
            f"handle = ServerHandle({str(self.root)!r}, hosts_override={HOSTS!r})\n"
            "handle.stop()\n"
        )
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))

    def test_http_run_controls_review_pool_and_terminal_contract(self):
        client, app = self.client()
        with client:
            service = app.state.service
            manager = service.context()["runs"]
            created = client.post("/api/v6/runs", json=dict(stages=[stage()], auto_start=False,
                                                           isolate_worktree=False)).json()
            self.assertTrue(created["ok"])
            rid = created["run"]["run_id"]
            prefix = f"/api/v6/runs/{rid}/stages/s1/"
            self.assertTrue(client.post(prefix + "start", json=dict(allow_failover=True)).json()["ok"])
            self.assertEqual(manager.wait(rid)["state"], "submitted")
            self.assertTrue(client.get(f"/api/v6/runs/{rid}/diff").json()["ok"])
            self.assertTrue(client.post("/api/v6/pool/upsert", json=dict(host="opencode", model="review/model", enabled=True)).json()["ok"])
            self.assertTrue(client.post("/api/v6/pool/workflow", json=dict(max_model_calls=20)).json()["ok"])
            response = client.post(prefix + "auto-review", json=dict(reviewer_host="opencode", reviewer_model="review/model")).json()
            self.assertTrue(response["ok"], response)
            self.assertEqual(manager.wait(rid)["stages"][0]["review"]["verdict"], "accepted")
            self.assertEqual(client.post(prefix + "verdict", json=dict(action="accept")).json()["run"]["state"], "accepted")
            another = client.post("/api/v6/runs", json=dict(stages=[stage()], auto_start=False, isolate_worktree=False)).json()["run"]
            cancelled = client.post(f"/api/v6/runs/{another['run_id']}/cancel", json=dict(reason="测试停止")).json()
            self.assertEqual(cancelled["run"]["state"], "cancelled")
            terminal_response = client.post("/api/v6/terminal/exec", json=dict(command="Write-Output 'api-terminal'")).json()
            if os.name != "nt" and not (shutil.which("pwsh") or shutil.which("powershell.exe")):
                self.assertFalse(terminal_response["ok"])
                self.assertIn("PowerShell 未安装", terminal_response["error"])
                self.assertFalse(service.context()["terminal"].status("default")["running"])
            else:
                self.assertTrue(terminal_response.get("started"), terminal_response.get("error"))
                service.context()["terminal"].wait("default")
                self.assertTrue(client.post("/api/v6/terminal/kill", json={}).json()["ok"])
            response = httpx.Response(200, json={"models": [{"name": "fixture-local"}]},
                                      request=httpx.Request("GET", "http://127.0.0.1:11434/api/tags"))
            with patch("v6_server.httpx.Client.get", return_value=response):
                catalog = client.post("/api/v6/pool/catalog-refresh", json=dict(host="local")).json()
            self.assertTrue(catalog["ok"], catalog)
            self.assertEqual(catalog["models"], ["fixture-local"])

    def test_reject_junction_project_and_storage_paths(self):
        link = Path(self.temp.name) / "alias"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.root), str(link))
        else:
            link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            V6Store(link)

    def test_six_source_files_pass_backup_secret_scanner(self):
        source = Path(self.temp.name) / "source"
        for relative in ("协作核心/v6_store.py", "协作核心/v6_collector.py", "协作核心/v6_runner.py",
                         "协作核心/v6_server.py", "协作核心/test_v6_backend.py", "桌面程序/v6_window.py"):
            target = source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(CORE.parent / relative, target)
        result = stage_clean_workbench(source, Path(self.temp.name) / "backup")
        self.assertEqual(result["count"], 6)


if __name__ == "__main__":
    unittest.main()
