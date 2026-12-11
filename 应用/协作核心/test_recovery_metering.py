"""Offline regression scenarios for dialogue recovery and native metering."""
import json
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
        self.root = Path(temp.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.store = V6Store(self.project, hosts_override={"gemini": True, "codex": True})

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
        def hold(store, data, cancel):
            started.set()
            release.wait(5)
        with patch("task_dialogue._send_chat", side_effect=hold):
            worker = threading.Thread(target=native_chat,args=(self.store,args,threading.Event()))
            worker.start()
            try:
                self.assertTrue(started.wait(2))
                with self.assertRaisesRegex(ValueError, "仍在执行"):
                    native_chat(self.store,args | {"action":"reconcile","turn_id":"original"},threading.Event())
            finally:
                release.set()
                worker.join(5)

    def test_codex_recovers_old_negative_cursor_once(self):
        root = self.root / "sessions"
        root.mkdir()
        for i, cwd in enumerate((str(self.project), chr(92)*2+"?"+chr(92)+str(self.project))):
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
        calls = self.store.ledger.export()["calls"]
        inputs = [o["value"] for c in calls for o in c["result"]["observations"] if o["metric"]=="input_tokens"]
        self.assertEqual(inputs,[7,7])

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
