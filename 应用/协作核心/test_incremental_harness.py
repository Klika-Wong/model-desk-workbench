import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from memory_flow import MemoryFlow, MemoryFlowError
from shared_memory import pinned_context
from project_connector import Exchange
from task_evidence import publish


class IndexTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        for method in ("_init_version_control","_version_control_commit"):
            mock=patch.object(MemoryFlow,method)
            mock.start()
            self.addCleanup(mock.stop)
        self.m=MemoryFlow(self.root)

    def snapshot(self):
        report,entries=self.m.indexed_entries()
        return (report["counts"],report["events"],entries,pinned_context(self.m),
                [self.m.query(q=word)["total"] for word in ("original","modified","测试")])

    def check_replay(self):
        expected=self.snapshot()
        self.m.rebuild_index()
        self.assertEqual(expected,self.snapshot())

    def test_only_touched_rows_and_full_replay_equivalence(self):
        m=self.m
        a=m.append_event("a","import","fact",dict(title="测试",body="original"))["entry_id"]
        m.append_event("a","pin","fact",{},entry_id=a)
        m.rebuild_index()
        other=MemoryFlow(self.root)
        with patch.object(MemoryFlow,"_load_events",side_effect=AssertionError("full replay")), \
             patch.object(MemoryFlow,"_write_index",side_effect=AssertionError("full rewrite")):
            other.append_event("b","propose","fact",dict(body="modified"),entry_id=a)
            self.assertEqual(m.query(q="original")["total"],0)
            self.assertEqual(m.query(q="modified")["total"],1)
            other.append_event("b","confirm","fact",{},entry_id=a)
            self.assertEqual(pinned_context(m)[0]["body"],"modified")
            other.append_event("b","discard","fact",{},entry_id=a)
            self.assertEqual(m.query(stage="discarded")["total"],1)
            other.append_event("c","restore","fact",{},entry_id=a)
            other.append_event("c","cite","fact",{},entry_id=a)
            self.assertEqual(m.indexed_counts()["active"],1)
            other.append_event("c","unpin","fact",{},entry_id=a)
            self.assertEqual(pinned_context(m),[])
        self.check_replay()

    def test_evidence_invalidates_and_restores_without_rebuild(self):
        p=self.root/"proof.md"
        p.write_bytes(b"old")
        files=[dict(path=p.name,sha256=hashlib.sha256(b"old").hexdigest())]
        self.m.append_event("a","import","fact",dict(body="proof"),evidence=dict(files=files))
        self.m.rebuild_index()
        with patch.object(self.m,"_load_events",side_effect=AssertionError):
            p.write_bytes(b"new")
            self.assertEqual(self.m.indexed_counts()["needs_review"],1)
            p.write_bytes(b"old")
            self.assertEqual(self.m.indexed_counts()["active"],1)
        self.check_replay()

    def test_external_edit_after_feed_refresh_and_malformed_log(self):
        m=self.m
        eid=m.append_event("a","import","fact",{"body":"original"})["entry_id"]
        m.rebuild_index()
        path=next(m.events_dir.glob("*.jsonl"))
        path.write_text(path.read_text("utf8").replace("original","modified!"), encoding="utf8")
        m.feed("reader",limit=1)
        m.append_event("b","propose","fact",{"title":"other"})
        self.assertEqual(m.query(q="modified")["total"],1)
        self.assertEqual(m.get_entry(eid)["body"],"modified!")
        path.write_text("broken\n",encoding="utf8")
        with self.assertRaises(MemoryFlowError):
            m.indexed_counts()

    def test_late_failure_rolls_back_projection(self):
        m=self.m
        m.rebuild_index()
        for i in range(3):
            m.append_event("a","import","fact",dict(title=str(i)))
        real=m._insert_entry
        def interrupted(*args):
            real(*args)
            raise RuntimeError("simulated")
        with patch.object(m,"_insert_entry",side_effect=interrupted):
            with self.assertRaises(RuntimeError):
                m.indexed_counts()
        self.assertEqual(m.indexed_counts()["total"],3)
        self.check_replay()


class ReuseTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.brief=self.root/"PROJECT_CONTEXT.md"
        self.brief.write_text("# Fixture\n\nSummary\n\n## Routes\n### match: ledger\n- readme.md\n",encoding="utf8")
        self.doc=self.root/"readme.md"
        self.doc.write_text("intro\nprivate fixture passage\nlast",encoding="utf8")
        (self.root/"app.py").write_text("pass")
        self.x=Exchange(self.root)
        self.task=self.new()
        plan=self.x.context_plan(self.task)
        source=plan["sources"][0]
        self.who=("codex","dev")
        self.read=self.x.context_read(self.task,source["path"],source["sha256"],plan["brief_sha256"],
                                     window_options=dict(cursor=6,size=18),reader=self.who)["read_id"]

    def new(self):
        return self.x.enqueue("ledger","check",["app.py"],["review"])["id"]

    def test_ownership_retraction_and_binding(self):
        publish(self.x,self.task,self.read,"review line two",self.who)
        with self.assertRaises(ValueError):
            publish(self.x,self.task,self.read,"replace",("codex","review"))
        with self.assertRaises(ValueError):
            publish(self.x,self.new(),self.read,"replace",self.who)
        with self.assertRaises(ValueError):
            publish(self.x,self.task,self.read,"a"*241,self.who)
        other=Exchange(self.root)
        plan=other.context_plan(self.task)
        self.assertEqual(plan["loaded_total"],1)
        self.assertEqual(plan["evidence"][0]["line"],2)
        self.assertNotIn("private fixture",json.dumps(plan))
        self.assertNotIn("evidence",other.context_plan(self.new()))
        publish(self.x,self.task,self.read,"",self.who)
        self.assertNotIn("evidence",other.context_plan(self.task))

    def test_stale_or_unrouted_proof_is_not_reused(self):
        publish(self.x,self.task,self.read,"note",self.who)
        self.doc.write_text("changed",encoding="utf8")
        self.assertNotIn("evidence",self.x.context_plan(self.task))
        with self.assertRaises(ValueError):
            publish(self.x,self.task,self.read,"new",self.who)
        self.doc.write_text("intro\nprivate fixture passage\nlast",encoding="utf8")
        self.brief.write_text("# Fixture\n\nNo routes.\n",encoding="utf8")
        self.assertNotIn("evidence",self.x.context_plan(self.task))

    def test_recovery_hides_previous_attempt(self):
        publish(self.x,self.task,self.read,"check",self.who)
        self.x.claim(self.task,"local")
        self.x.recover(self.task,"interrupted")
        self.assertNotIn("evidence",self.x.context_plan(self.task))
