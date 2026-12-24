"""Temporary projects only. No online model or user settings."""
import json
from pathlib import Path
import tempfile
import unittest

from memory_flow import MemoryFlowError
from task_dialogue import Turn, task_context, shared_progress
from v6_store import V6Store


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root/"proof.md").write_text("example", encoding="utf8")
        self.store = V6Store(self.root)
        self.m = self.store.memory
        self.x = self.store.ledger.exchange
        self.t = self.x.enqueue("demo","review evidence",["proof.md"],["verify"])["id"]

    def turn(self, host, status="completed"):
        turn = Turn(self.store,self.t,host,"demo","private question",task_context(self.store,self.t,host))
        turn.bind("session-"+host)
        turn.visible("private response")
        turn.finish(status)
        return turn

    def test_swap_restart_and_delta(self):
        first = self.turn("codex")
        self.assertEqual(json.loads(first.delta["progress"]), {"state":"queued"})
        claimed = self.x.claim(self.t,"worker")
        self.x.submit(self.t,claimed["claim"],"published evidence")
        self.x.task_handoff(self.t,"shared note",0,"owner")
        second = self.turn("antigravity")
        self.assertIn("published evidence",second.prompt)
        self.assertIn("shared note",second.prompt)
        self.assertNotIn("private response",second.prompt)
        self.assertNotIn(claimed["claim"],second.prompt)
        progress = json.loads(second.delta["progress"])
        self.assertEqual(progress["state"],"review")
        self.assertEqual(progress["other_hosts"][0]["host"],"codex")
        self.x.review(self.t,"blocked","fix the documentation")
        self.store = V6Store(self.root)
        back = self.turn("codex")
        self.assertEqual(back.native,"session-codex")
        self.assertEqual(set(back.delta),{"handoff","progress"})
        self.assertIn("fix the documentation",back.prompt)
        self.assertEqual(self.turn("codex").prompt,"private question")

    def test_unknown_peer_is_never_a_completed_result(self):
        self.turn("claude","unknown")
        data = shared_progress(self.store,self.x.get(self.t),"gemini")
        self.assertEqual(data["other_hosts"][0]["status"],"unknown")
        self.assertNotIn("private",str(data))
        with self.assertRaises(ValueError):
            self.turn("claude")
        other = self.x.enqueue("other","next",["proof.md"],["new"])["id"]
        self.assertNotIn("other_hosts",shared_progress(self.store,self.x.get(other),"gemini"))

    def test_bounded_summary(self):
        claimed = self.x.claim(self.t,"worker")
        self.x.submit(self.t,claimed["claim"],"x"*1000)
        for host in ("codex","claude","gemini","antigravity","opencode","workbuddy"):
            p = json.loads(task_context(self.store,self.t,host)["progress"])
            self.assertTrue(p["summary_truncated"])
            self.assertEqual(len(p["summary"]),600)

    def remember(self, body, title="build", kind="fact"):
        self.store.memory_mutate(dict(action="propose",title=title,text=body,kind=kind,
                                     response="compact"),authenticated=True)
        eid = self.m._load_events()[-1]["entry_id"]
        if kind == "decision":
            self.store.memory_mutate(dict(action="confirm",entry_id=eid,response="compact"),authenticated=True)
        return eid

    def change(self, old, new):
        return dict(action="supersede",entry_id=old,replacement_id=new,
                    entry_seq=self.m.get_entry(old)["seq"],replacement_seq=self.m.get_entry(new)["seq"],
                    response="compact")

    def test_supersede_with_receipt_and_restore_guard(self):
        old = self.remember("legacy",kind="decision")
        self.m.append_event("owner","pin","decision",{},entry_id=old)
        new = self.remember("current",kind="decision")
        self.m.append_event("owner","pin","decision",{},entry_id=new)
        self.turn("codex")
        self.assertEqual(self.m.desktop_view("detail",entry_id=new)["versions"][0]["id"],old)
        self.store.memory_mutate(self.change(old,new),authenticated=True)
        previous = self.m.desktop_view("detail",entry_id=old)["entry"]
        self.assertEqual(previous["superseded_by"],new)
        self.assertFalse(previous["pinned"])
        for action in ("confirm","pin","restore","discard"):
            with self.assertRaises(MemoryFlowError):
                self.store.memory_mutate(dict(entry_id=old,action=action),authenticated=True)
        resumed = self.turn("codex")
        self.assertEqual(resumed.removed,["memory/"+old])
        self.assertNotIn("legacy",resumed.prompt)
        self.assertEqual(self.m.query(stage="active")["total"],1)

    def test_stale_or_unrelated_replacements_fail(self):
        old = self.remember("v1")
        new = self.remember("v2")
        other = self.remember("v3","separate")
        stale = self.change(old,new)
        self.m.append_event("user","pin","fact",{},entry_id=new)
        for request in [stale,self.change(old,other),self.change(old,old)]:
            with self.assertRaises(MemoryFlowError):
                self.store.memory_mutate(request,authenticated=True)
        self.assertEqual(self.m.query(stage="active")["total"],3)
        with self.assertRaises(PermissionError):
            self.store.memory_mutate(self.change(old,new))

    def test_progress_http_rejects_wrong_project_and_stale_handoff(self):
        import test_v6_backend as fixture
        app = fixture.V6BackendTests()
        app.setUp()
        self.addCleanup(app.tearDown)
        client, _ = app.client()
        (app.root/"check.md").write_text("test",encoding="utf8")
        exchange = app.store.ledger.exchange
        task = exchange.enqueue("demo","goal",["check.md"],["verify"])["id"]
        endpoint = "/api/v6/workspace/task-progress"
        params = dict(project=str(app.root), task_id=task, host="codex")
        with client:
            self.assertEqual(client.get(endpoint,params=params).json()["handoff"]["revision"],0)
            saved = client.post(endpoint,json=dict(**params,revision=0,summary="approved handoff"))
            self.assertEqual(saved.json()["revision"],1)
            other = dict(params,host="antigravity")
            self.assertEqual(client.get(endpoint,params=other).json()["handoff"]["summary"],"approved handoff")
            for bad in (dict(other,revision=0),dict(other,project=str(self.root),revision=1)):
                self.assertGreaterEqual(client.post(endpoint,json=dict(**bad,summary="stale")).status_code,400)
            self.assertEqual(exchange.task_handoff(task)["revision"],1)
