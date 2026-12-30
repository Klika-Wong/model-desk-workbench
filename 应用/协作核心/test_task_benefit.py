import json
from pathlib import Path
import sys
import tempfile
import unittest

from v6_collector import NativeCollector
from v6_store import V6Store, dumps
from task_benefit import estimate


class TaskBenefitTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = V6Store(self.root)
        self.history = self.root / "history"
        self.history.mkdir()
        self.collector = NativeCollector(self.store, sessions_root=self.history)
        self.prompt = "评审两张截图中的导航菜单"
        self.run = self.store.create_run(dict(stages=[dict(host="codex", model="fixture",
                                                          prompt=self.prompt)]))
        self.rid = self.run["run_id"]

    def native(self, sid, total, *, prompt=None, source="cli", model="fixture", project=None, verdict="验收通过"):
        stamp = "2025-01-02T01:00:00Z"
        def event(t, **data):
            return dict(type="event_msg", timestamp=stamp, payload=dict(type=t, **data))
        rows = [dict(type="session_meta", payload=dict(id=sid, model=model, source=source, cwd=str(project or self.root))),
                dict(type="turn_context", payload=dict(model=model, effort="medium")),
                event("user_message", message=prompt or self.prompt),
                event("token_count", info=dict(total_token_usage=dict(input_tokens=total, output_tokens=0)))]
        if verdict:
            rows.append(event("user_message", message=verdict))
        rows.append(event("task_complete"))
        (self.history / (sid + ".jsonl")).write_text("".join(dumps(r)+"\n" for r in rows), encoding="utf-8")

    def call(self, key, n):
        self.store.ledger.begin(key, dict(task_id=self.rid+":s1",phase="implement",attempt=1,
                                agent="codex",model="fixture",usage_profile="v6-native-stream"))
        self.store.ledger.finish(key, "completed", 1, [
            dict(id=key,metric=metric,quality="actual" if val is not None else "unknown",source="codex",value=val)
            for metric,val in [("input_tokens", n),("output_tokens", 0)]])

    def test_native_history_to_estimate(self):
        for i, n in enumerate([80, 100, 120]):
            self.native("direct"+str(i), n, verdict="验收不通过")
        self.native("owned", 900)
        self.store.set_value("native_owner:owned", "workbench-call")
        self.native("automatic", 900, source="exec")
        self.native("different", 900, prompt="评审五张截图中的导航菜单")
        self.native("multi", 900, verdict="再完成一个任务")
        self.native("othermodel", 900, model="other")
        self.native("elsewhere", 900, project=self.root.parent)
        self.collector.collect_codex()
        self.call("first", 45)
        self.call("review", 30)
        def accepted(run):
            run["state"] = run["stages"][0]["state"] = "accepted"
        self.store.mutate_run(self.rid, accepted)
        before = self.store.ledger.page()["total"]
        result = estimate(self.store, self.rid)
        self.assertEqual((result["tokens"],result["baseline"],result["saving"],result["completion_delta"]),
                         (75,100,25,100))
        self.assertEqual(len(result["samples"]), 3)
        self.assertEqual(result["token_range"], [80,120])
        self.assertEqual(estimate(self.store, self.rid), result)
        self.assertEqual(self.store.ledger.page()["total"], before)
        self.call("missing", None)
        self.assertIsNone(estimate(self.store,self.rid)["tokens"])

    def test_connector_api_and_project_binding(self):
        from starlette.testclient import TestClient
        from v6_server import create_app
        (self.root / "proof.txt").write_text("fixture")
        item = self.store.ledger.exchange.enqueue("评审截图", self.prompt, ["proof.txt"], ["证据齐全"])
        app = create_app(self.root)
        with TestClient(app, base_url="http://127.0.0.1") as client:
            client.headers["X-WB-Nonce"] = app.state.auth_nonce
            api = "/api/v6/workspace/"
            project = dict(project=str(self.store.project))
            tasks = client.get(api + "cooperative-tasks", params=project).json()["tasks"]
            self.assertEqual(tasks[0]["id"], item["id"])
            url = api + "cooperative-tasks/" + item["id"] + "/benefit"
            result = client.get(url, params=project).json()
            self.assertTrue(result["partial"])
            self.assertEqual((result["stages"], result["accepted"], result["tokens"]), (1, 0, None))
            self.assertEqual(client.get(url, params={"project":"other"}).status_code, 409)
            self.assertEqual(client.get(api+"resources/calls",params=project).json()["total"], 0)
            self.assertEqual(client.get(api+"resources/skills",params={"project":"other"}).status_code, 409)

    def test_antigravity_per_turn_task_usage(self):
        from project_resources import invocation_page
        (self.root / "proof.txt").write_text("fixture")
        ex = self.store.ledger.exchange
        task = ex.enqueue("评审", self.prompt, ["proof.txt"], ["通过"])
        other = ex.enqueue("另一项", "检查界面", ["proof.txt"], ["通过"])
        ledger = self.store.ledger
        def reserve(t):
            return ledger.reserve_agy_turn(t["id"], "session-1", "fixture")
        from antigravity_acp import AntigravityChat
        from unittest.mock import patch
        import re
        chat = AntigravityChat(self.root, self.store)
        chat.session = "session-1"
        chat.topic = task["id"]
        chat.state.update(phase="ready", model="fixture", models=[dict(id="fixture")])
        with patch("antigravity_acp.check_personal_route"), patch.object(chat, "call") as send:
            args = dict(text="review", session="session-1", model="fixture")
            with self.assertRaises(ValueError):
                chat.action("prompt", args | dict(task_id="invalid"))
            send.assert_not_called()
            chat.action("prompt", args | dict(task_id=task["id"]))
            receipt = re.match(r"\[workbench-turn=([a-f0-9]{32})\]", send.call_args.args[1]["prompt"][0]["text"])[1]
        second = reserve(other)
        path = self.history / "transcript.jsonl"
        def user(marker=None):
            content = ("[workbench-turn=" + marker + "]\n" if marker else "") + "review"
            return dict(source="USER_EXPLICIT", type="USER_INPUT",
                        content="<USER_REQUEST>\n" + content + "\n</USER_REQUEST>")
        def response(i, n):
            return dict(source="MODEL", type="PLANNER_RESPONSE", status="DONE", model="fixture",
                        step_index=i, created_at="2026-12-01T01:00:00Z", input_tokens=n, output_tokens=2)
        rows = [user(), response(1, 100), user(receipt), response(3, 10), response(4, 8),
                user(second), response(6, 6), user(), response(8, 80)]
        path.write_text("".join(dumps(row)+"\n" for row in rows), encoding="utf-8")
        self.collector.google_root = self.history
        native_path = self.history / "antigravity-cli/brain/session-1/.system_generated/logs/transcript.jsonl"
        native_path.parent.mkdir(parents=True)
        path.rename(native_path)
        self.collector.sync_agy_turn("session-1")
        self.assertEqual(ledger.page()["total"], 3)
        self.collector.sync_agy_turn("session-1")
        self.collector._google_file(native_path, "antigravity", "session-1")
        self.assertEqual(ledger.page()["total"], 5)
        first = estimate(self.store, task["id"], connector=True)
        self.assertEqual((first["tokens"], first["calls"], first["pending_turns"]), (22, 2, 0))
        self.assertEqual(estimate(self.store, other["id"], connector=True)["tokens"], 8)
        self.assertEqual(len([r for r in invocation_page(ledger)["calls"] if r["task"] == task["id"]]), 2)
        delayed = reserve(task)
        delayed_row = response(10, 4)
        delayed_row.pop("input_tokens")
        rows.extend([user(delayed), delayed_row])
        native_path.write_text("".join(dumps(row)+"\n" for row in rows), encoding="utf-8")
        self.collector.sync_agy_turn("session-1")
        self.assertIsNone(estimate(self.store, task["id"], connector=True)["tokens"])
        delayed_row["input_tokens"] = 4
        native_path.write_text("".join(dumps(row)+"\n" for row in rows), encoding="utf-8")
        self.collector.sync_agy_turn("session-1")
        self.assertEqual(ledger.page()["total"], 6)
        reserve(task)
        pending = estimate(self.store, task["id"], connector=True)
        self.assertEqual((pending["pending_turns"],pending["tokens"]), (1, 28))

    def test_workbuddy_connector_records_once_and_preserves_response(self):
        from unittest.mock import patch
        from workbuddy_gateway import ask_project
        from project_resources import invocation_page
        (self.root / "proof.txt").write_text("fixture")
        task = self.store.ledger.exchange.enqueue("评审", self.prompt, ["proof.txt"], ["通过"])
        payload = {"model": "fixture", "max_tokens": 64, "messages": [{"role":"user", "content":"private-fixture-input"}]}
        reply = dict(type="message", model="fixture", content=[dict(type="text",text="private-fixture-output")],
                     usage=dict(input_tokens=8,output_tokens=0,cache_read_input_tokens=3))
        with patch("workbuddy_gateway.request_local", return_value=reply) as relay:
            with self.assertRaises(ValueError):
                ask_project(self.root, payload, "nonexistent-task")
            relay.assert_not_called()
            self.assertEqual(ask_project(self.root, payload, task["id"]), reply)
            relay.assert_called_once_with("/v1/messages", payload)
            self.assertEqual(ask_project(self.root, payload), reply)
        result = estimate(self.store, task["id"], connector=True)
        self.assertEqual((result["calls"], result["tokens"]), (1,8))
        self.assertEqual(result["by_model"], [dict(host="workbuddy", model="fixture", calls=1, tokens=8)])
        page = invocation_page(self.store.ledger)
        self.assertEqual(page["total"], 2)
        self.assertEqual(page["calls"][0]["applied_model"], "fixture")
        metrics = {o["metric"]:o["value"] for o in page["calls"][0]["observations"]}
        self.assertEqual(metrics["cache_read_tokens"],3)
        self.assertIsNone(metrics["cache_write_tokens"])
        self.assertEqual({row["task"] for row in page["calls"]}, {task["id"], "project:workbuddy"})
        self.assertNotIn("private-fixture", dumps(self.store.ledger.export()))
        with patch("workbuddy_gateway.request_local",return_value={"state":"unreachable"}):
            self.assertEqual(ask_project(self.root, payload, task["id"]), {"state":"unreachable"})
        result = estimate(self.store,task["id"],connector=True)
        self.assertEqual(result["calls"], 2)
        self.assertIsNone(result["tokens"])
        self.assertEqual(invocation_page(self.store.ledger)["calls"][0]["outcome"], "interrupted")

    def test_top_seven_filter_owned_and_replace_weaker_matches(self):
        from benefits.matching import PREFIX, signature
        from benefits.estimate import historical_samples
        from datetime import datetime, timezone
        scope = signature(self.prompt)
        def profile(sid, words):
            return dict(agent="codex", model="fixture", sid=sid, end="2020-01-01T00:00:00Z",
                        scope=dict(scope, words=words))
        with self.store.connect(write=True) as state, self.store.ledger.exchange.connect() as ledger:
            for i in range(20):
                sid = f"s{i:02}"
                words = list(scope["words"]) if i >= 12 else [*scope["words"], "extra"]
                state.execute("INSERT INTO v6_kv VALUES(?,?)", (PREFIX + sid, dumps(profile(sid, words))))
            state.execute("INSERT INTO v6_kv VALUES('native_owner:s12','true')")
            state.execute("INSERT INTO v6_kv VALUES('agy_session:project:topic',?)", (dumps("s13"),))
            matches = historical_samples(ledger, state, scope, {("codex", "fixture")}, set(),
                                         datetime(2025, 1, 1, tzinfo=timezone.utc))
        self.assertEqual([m["session"] for m in matches], ["s14","s15","s16","s17","s18","s19","s00"])
        self.assertTrue(all(m["tokens"] is None for m in matches))

    def test_native_index_merge_keeps_conflicts_and_cli_log_priority(self):
        import sqlite3
        from contextlib import closing
        self.collector.google_root = self.history
        expected = self.root.as_uri()
        other = self.root.parent.as_uri()
        for folder, rows in (("antigravity-cli", [("shared", expected), ("cross", other), ("only-other", other)]),
                             ("antigravity", [("shared", expected), ("cross", expected), ("only-other", other)])):
            directory = self.history / folder
            directory.mkdir()
            with closing(sqlite3.connect(directory / "conversation_summaries.db")) as db, db:
                db.execute("CREATE TABLE conversation_summaries(conversation_id TEXT PRIMARY KEY,workspace_uris TEXT)")
                db.executemany("INSERT INTO conversation_summaries VALUES(?,?)",
                               [(sid, json.dumps([uri])) for sid,uri in reversed(rows)])
            log = directory / "brain/shared/.system_generated/logs/transcript.jsonl"
            log.parent.mkdir(parents=True)
            log.touch()
        sessions, ambiguous, index_count = self.collector._agy_sources()
        self.assertEqual(set(sessions), {"cross", "shared"})
        self.assertIn("antigravity-cli", sessions["shared"].parts)
        self.assertEqual((ambiguous, index_count), ({"cross"}, 2))
        from unittest.mock import patch
        with patch.object(self.collector, "_google_file", return_value=1) as read:
            self.assertEqual(self.collector.collect_antigravity()[0], 1)
            self.assertEqual(read.call_args.args[2], "shared")
            (self.root / "proof.txt").write_text("fixture")
            task = self.store.ledger.exchange.enqueue("核对", self.prompt, ["proof.txt"], ["已验收"])
            self.store.ledger.reserve_agy_turn(task["id"], "cross", "fixture")
            read.reset_mock()
            self.assertEqual(self.collector.collect_antigravity()[0], 2)
            self.assertEqual({call.args[2]: call.kwargs["owned_only"] for call in read.call_args_list},
                             {"cross": True, "shared": False})

    @unittest.skipUnless(sys.platform == "darwin", "macOS system aliases")
    def test_mac_antigravity_local_uri_alias_preserves_multiple_workspace_guard(self):
        import sqlite3
        from contextlib import closing
        from unittest.mock import patch
        self.collector.google_root = self.history
        directory = self.history / "antigravity-cli"
        directory.mkdir()
        virtual = Path("/tmp") / self.root.name / "Case A 目录"
        physical = Path("/private") / virtual.relative_to("/")
        local = virtual.as_uri()
        remote = local.replace("file:///", "file://host/")
        cases = {"local": [local, physical.as_uri()], "mixed": [local, remote], "remote": [remote],
                 "query": [local + "?other"], "fragment": [local + "#other"],
                 "uncertain": [local, None], "invalid": [local + "%FF"],
                 "traversal": [local + "/%2E%2E/Case%20A%20目录"], "case": [local.replace("Case", "case")],
                 "encoded_slash": [local.replace("/tmp/", "/tmp%2F")]}
        with closing(sqlite3.connect(directory / "conversation_summaries.db")) as db, db:
            db.execute("CREATE TABLE conversation_summaries(conversation_id TEXT PRIMARY KEY,workspace_uris TEXT)")
            db.executemany("INSERT INTO conversation_summaries VALUES(?,?)",
                           [(sid, json.dumps(uris)) for sid, uris in cases.items()])
        with patch.object(self.store, "project", physical):
            sessions, ambiguous, count = self.collector._agy_sources()
        self.assertEqual((set(sessions), ambiguous, count), ({"local", "mixed", "uncertain"}, {"mixed", "uncertain"}, 1))

    def test_missing_and_zero(self):
        self.native("single", 0, verdict="")
        self.collector.collect_codex()
        self.call("zero", 0)
        result = estimate(self.store,self.rid)
        self.assertEqual(result["tokens"], 0)
        self.assertEqual(result["token_range"], [0,0])
        self.assertIsNone(result["baseline"])
        self.assertIsNone(result["completion_delta"])
