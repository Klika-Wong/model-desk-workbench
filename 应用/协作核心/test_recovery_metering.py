"""Offline regression scenarios for dialogue recovery and native metering."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from account_limits import codex_limits
from task_dialogue import Turn, native_chat
from v6_collector import NativeCollector
from v6_runner import RunManager, StreamingExecutor
from v6_store import V6Store, digest


class RecoveryMeteringTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve(strict=True)
        self.project = self.root / "project"
        self.project.mkdir()
        self.store = V6Store(self.project, hosts_override={"gemini": True, "codex": True})

    def google_log(self):
        collector = NativeCollector(self.store)
        collector.google_root = self.root / "google"
        chats = collector.google_root / "tmp/fixture/chats"
        chats.mkdir(parents=True)
        (chats.parent / ".project_root").write_text(str(self.project), encoding="utf-8")
        return collector, chats / "session-fixture.jsonl"

    @staticmethod
    def gemini_row(number):
        row = dict(sessionId="fixture", id=str(number), type="gemini", model="fixture",
                   timestamp="2026-12-12T00:00:00Z", tokens=dict(input=number, output=0),
                   content="离线夹具")
        return json.dumps(row, ensure_ascii=False).encode("utf-8")

    def test_google_split_utf8_tail_then_append_and_reopen(self):
        collector, path = self.google_log()
        tail = self.gemini_row(2)
        cut = tail.index("离".encode()) + 1
        path.write_bytes(b"\xef\xbb\xbf" + self.gemini_row(1) + b"\r\n" + tail[:cut])
        count, note = collector.collect_gemini()
        self.assertEqual(count, 1)
        self.assertIn("第 2 行未结束", note)
        self.assertEqual(collector.collect_gemini(), (0, note))
        with path.open("ab") as stream:
            stream.write(tail[cut:])  # Valid final record without terminating newline.
        reopened = NativeCollector(self.project)
        reopened.google_root = collector.google_root
        count, note = reopened.collect_gemini()
        self.assertEqual(count, 1)
        self.assertNotIn("未结束", note)
        self.assertEqual(reopened.collect_gemini()[0], 0)
        inputs = [o["value"] for c in reopened.store.ledger.export()["calls"]
                  for o in c["result"]["observations"] if o["metric"] == "input_tokens"]
        self.assertEqual(sorted(inputs), [1, 2])

    def test_google_bad_lines_report_location_and_do_not_block_later_usage(self):
        collector, path = self.google_log()
        bad_time = dict(json.loads(self.gemini_row(4)), timestamp="invalid-fixture")
        path.write_bytes(b"\n".join([self.gemini_row(1), b"{private-fixture}", b"\xff",
                                     json.dumps(bad_time).encode(), self.gemini_row(3)]))
        count, note = collector.collect_gemini()
        self.assertEqual(count, 2)
        self.assertIn(path.name, note)
        self.assertIn("3 个坏行（首个在第 2 行）", note)
        self.assertNotIn("private-fixture", note)
        self.assertEqual(collector.collect_gemini(), (0, note))
        path.write_bytes(b"\n".join(self.gemini_row(i) for i in (1, 2, 3)))
        count, note = collector.collect_gemini()
        self.assertEqual(count, 1)
        self.assertNotIn("坏行", note)
        self.assertEqual(collector.collect_gemini()[0], 0)
        self.assertEqual(len(self.store.ledger.export()["calls"]), 3)

    def test_damaged_antigravity_row_breaks_task_attribution(self):
        ledger = self.store.ledger
        (self.project / "fixture.md").write_text("fixture", encoding="utf-8")
        task = ledger.exchange.enqueue("fixture", "review", ["fixture.md"], ["done"])
        turns = [ledger.reserve_agy_turn(task["id"], "session", "fixture") for _ in range(2)]
        def user(turn):
            return dict(source="USER_EXPLICIT", type="USER_INPUT", content=f"[workbench-turn={turn}]\nfixture")
        def reply(n):
            return dict(source="MODEL", type="PLANNER_RESPONSE", status="DONE", step_index=n,
                        model="fixture", created_at="2026-12-12T00:00:00Z", input_tokens=n, output_tokens=1)
        collector = NativeCollector(self.store)
        collector.google_root = self.root
        path = self.root / "transcript.jsonl"
        lines = [json.dumps(user(turns[0])), json.dumps(reply(1)), "{bad}", json.dumps(reply(2)),
                 json.dumps(user(turns[1])), json.dumps(reply(3))]
        path.write_text("\n".join(lines), encoding="utf-8")
        self.assertEqual(collector._google_file(path, "antigravity", "session", owned_only=True), 2)
        with ledger.exchange.connect() as db:
            links = dict(db.execute("SELECT turn_id, call_id FROM agy_turn_calls"))
        self.assertEqual(links, {turn: "antigravity-native-" + digest(["session", n])[:48]
                                 for turn, n in zip(turns, (1, 3))})



    def test_confirm_orphan_after_restart_without_resending(self):
        from starlette.testclient import TestClient
        from v6_server import create_app

        (self.project / "proof.md").write_text("fixture", encoding="utf8")
        for status in ("pending", "unknown"):
            task = self.store.ledger.exchange.enqueue("fixture", "goal", ["proof.md"], ["review"])["id"]
            original = Turn(self.store, task, "codex", "model", "original", {"goal": "old"})
            original.bind("original-session")
            if status == "unknown":
                original.finish(status)
            app = create_app(self.project)
            with TestClient(app, base_url="http://127.0.0.1") as client:
                client.headers["X-WB-Nonce"] = app.state.auth_nonce
                body = dict(project=str(self.project), task_id=task, host="codex", action="reconcile", turn_id=original.id)
                path = "/api/v6/workspace/task-dialogue"
                with patch("task_dialogue._send_chat") as dispatch:
                    self.assertFalse(client.post(path, json=body | {"turn_id":"stale"}).json()["ok"])
                    self.assertEqual(client.post(path, json=body).json()["status"], "reconciled")
                    self.assertFalse(client.post(path, json=body).json()["ok"])
                    dispatch.assert_not_called()
            turn = Turn(self.store, task, "codex", "model", "next", {"goal":"old"})
            self.assertEqual(turn.native, "original-session")
            self.assertEqual(turn.delta, {"goal":"old"})

    def test_cannot_reconcile_a_live_send(self):
        started, release = threading.Event(), threading.Event()
        args = dict(task_id="task",host="codex")
        def hold(store, data, cancel, report=None, *, submission=None):
            self.assertIsNone(submission)
            started.set()
            self.assertTrue(release.wait(5))
        with patch("task_dialogue._send_chat", side_effect=hold) as send, ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(native_chat, self.store, args, threading.Event())
            try:
                self.assertTrue(started.wait(2))
                with self.assertRaisesRegex(ValueError, "仍在执行"):
                    native_chat(self.store,args | {"action":"reconcile","turn_id":"original"},threading.Event())
            finally:
                release.set()
                worker.result(timeout=5)  # Surface errors in the worker as test failures.
            send.assert_called_once()

    def test_codex_recovers_old_negative_cursor_once(self):
        root = self.root / "sessions"
        root.mkdir()
        project = str(self.store.project)
        # A second spelling of the same absolute path, local to the host OS.
        if os.name == "nt":
            alternate = "\\\\?\\" + ("UNC\\" + project[2:] if project.startswith("\\\\") else project)
        else:
            alternate = project + "/."
        for i, cwd in enumerate((project, alternate)):
            path = root / (str(i)+".jsonl")
            rows = [dict(type="session_meta",payload=dict(id=str(i),cwd=cwd,source="cli")),
                    dict(type="event_msg",timestamp="2026-12-01T04:00:00Z",payload=dict(type="token_count",
                         info=dict(total_token_usage=dict(input_tokens=7,output_tokens=2))))]
            path.write_text("".join(json.dumps(row)+"\n" for row in rows),encoding="utf8")
            if i:
                stat = path.stat()
                self.store.set_value("native_scope_cursor_v1:"+digest(str(path)),
                                     dict(matched=False,identity=[stat.st_dev,stat.st_ino],offset=stat.st_size))
        collector = NativeCollector(self.store,sessions_root=root)
        self.assertEqual(collector.collect_codex(),2)
        self.assertEqual(collector.collect_codex(),0)
        cursor = self.store.get_value("native_scope_cursor_v2:" + digest(str(path)))
        self.assertIs(cursor["matched"], True)
        self.assertEqual(cursor["offset"], path.stat().st_size)
        calls = self.store.ledger.export()["calls"]
        inputs = [o["value"] for c in calls for o in c["result"]["observations"] if o["metric"]=="input_tokens"]
        self.assertEqual(inputs,[7,7])

    @unittest.skipUnless(sys.platform == "darwin", "macOS system aliases")
    def test_mac_codex_alias_recovers_negative_cursor_without_widening_scope(self):
        root = self.root / "sessions"
        root.mkdir()
        # Only the recorded project label is virtual. Files and the ledger stay in the fixture.
        alias = Path("/tmp") / self.root.name / "project"
        physical = Path("/private") / alias.relative_to("/")
        cases = (str(alias), str(alias) + "/child/..", str(alias) + "-other", "\\\\?\\" + str(physical))
        for i, cwd in enumerate(cases):
            path = root / f"{i}.jsonl"
            rows = [dict(type="session_meta", payload=dict(id=str(i), cwd=cwd, source="cli")),
                    dict(type="event_msg", timestamp="2026-12-01T04:00:00Z",
                         payload=dict(type="token_count", info=dict(total_token_usage=dict(input_tokens=7+i))))]
            path.write_text("".join(json.dumps(row)+"\n" for row in rows), encoding="utf8")
            stat = path.stat()
            self.store.set_value("native_scope_cursor_v2:" + digest(str(path)),
                                 dict(matched=False, identity=[stat.st_dev, stat.st_ino], offset=stat.st_size))
        with patch.object(self.store, "project", physical):
            collector = NativeCollector(self.store, sessions_root=root)
            self.assertEqual(collector.collect_codex(), 1)
            self.assertEqual(collector.codex_sessions, 1)
            with patch.object(Path, "open", side_effect=AssertionError("already checked")):
                self.assertEqual(collector.collect_codex(), 0)
        call, = self.store.ledger.export()["calls"]
        self.assertEqual(call["metadata"]["task_id"], "native:0")

    @unittest.skipUnless(sys.platform == "darwin", "macOS system aliases")
    def test_mac_codex_keeps_positive_cursor_and_rejects_user_links(self):
        from v6_collector import _project_key
        link = self.root / "local-link"
        link.symlink_to(self.project, target_is_directory=True)
        self.assertNotEqual(_project_key(link), _project_key(self.project))
        self.assertIsNone(_project_key("relative"))
        self.assertIsNone(_project_key(None))
        root = self.root / "sessions"
        root.mkdir()
        path = root / "positive.jsonl"
        path.write_bytes(b"previously checked\n")
        stat = path.stat()
        self.store.set_value("native_scope_cursor_v2:" + digest(str(path)),
                             dict(matched=True, identity=[stat.st_dev, stat.st_ino], offset=stat.st_size,
                                  session_id="previous", totals={"input_tokens": 7}))
        event = dict(type="event_msg", timestamp="2026-12-01T04:00:01Z",
                     payload=dict(type="token_count", info=dict(total_token_usage=dict(input_tokens=10))))
        with path.open("a", encoding="utf8") as stream:
            stream.write(json.dumps(event) + "\n")
        with patch.object(self.store, "project", Path("/private/tmp") / self.root.name / "project"):
            collector = NativeCollector(self.store, sessions_root=root)
            self.assertEqual(collector.collect_codex(), 1)
        call, = self.store.ledger.export()["calls"]
        self.assertEqual([o["value"] for o in call["result"]["observations"] if o["metric"] == "input_tokens"], [3])

    @unittest.skipUnless(sys.platform == "darwin", "macOS system aliases")
    def test_mac_gemini_marker_needs_a_verified_system_alias(self):
        collector, path = self.google_log()
        alias = Path("/var") / self.root.name / "project"
        physical = Path("/private") / alias.relative_to("/")
        (path.parent.parent / ".project_root").write_text(str(alias), encoding="utf8")
        path.write_bytes(self.gemini_row(1))
        with patch.object(self.store, "project", physical):
            with patch.object(Path, "readlink", return_value=Path("private/unexpected")):
                self.assertEqual(collector.collect_gemini()[0], 0)
            self.assertEqual(collector.collect_gemini()[0], 1)
            self.assertEqual(collector.collect_gemini()[0], 0)

    def test_gemini_stage_and_native_import_have_one_owner(self):
        self.store.upsert_model(dict(host="gemini",model="fixture",default_effort="default",enabled=True))
        manager = RunManager(self.store, runner_override=StreamingExecutor())
        self.addCleanup(manager.shutdown)
        project_dir = self.root / "google/tmp/project"
        chats = project_dir / "chats"
        chats.mkdir(parents=True)
        (project_dir / ".project_root").write_text(str(self.project),encoding="utf8")
        collector = NativeCollector(self.store)
        collector.google_root = self.root / "google"
        def spawn(command,cwd,env):
            sid = command[command.index("--session-id")+1]
            self.assertTrue(self.store.get_value("native_owner:"+sid))
            msg = dict(type="gemini",id="one",timestamp="2026-12-11T03:00:00Z",model="fixture",tokens=dict(input=8,output=3))
            (chats/"session-fixture.json").write_text(json.dumps(dict(sessionId=sid,messages=[msg])),encoding="utf8")
            events = [dict(type="init",session_id=sid),dict(type="message",role="assistant",content="done"),
                      dict(type="result",stats=dict(input_tokens=8,output_tokens=3))]
            cmd = [sys.executable,"-c","print("+repr("\n".join(map(json.dumps,events)))+")"]
            return subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        from test_v6_backend import stage
        with patch("v6_runner._spawn",side_effect=spawn), patch("harness_keys.settings_dir",return_value=self.root), patch("v6_runner.shutil.which",return_value="fixture"):
            run = manager.create(dict(stages=[stage(host="gemini",model="fixture",effort="default")],isolate_worktree=False))
            self.assertEqual(manager.wait(run["run_id"])["state"],"submitted")
        self.assertEqual(collector.collect_gemini()[0],0)
        self.assertEqual(collector.collect_gemini()[0],0)
        calls = self.store.ledger.export()["calls"]
        self.assertEqual(len(calls),1)
        usage = {o["metric"]:o["value"] for o in calls[0]["result"]["observations"]}
        self.assertEqual((usage["input_tokens"],usage["output_tokens"]),(8,3))

    def test_quota_at_one_am_reads_local_day_and_utc_day(self):
        now = datetime(2026,12,10,17,tzinfo=timezone.utc)
        for day,stamp,used in (("2026/12/10","2026-12-10T16:30:00Z",30),("2026/12/11",now.isoformat(),10)):
            folder = self.root / day
            folder.mkdir(parents=True)
            window = dict(used_percent=used,window_minutes=300,resets_at=int(now.timestamp())+3600)
            row = dict(type="event_msg",timestamp=stamp,payload=dict(type="token_count",rate_limits=dict(primary=window)))
            (folder/"quota.jsonl").write_text(json.dumps(row)+"\n",encoding="utf8")
            self.assertEqual(codex_limits(self.root,now)["meters"][0]["remaining"],100-used)
