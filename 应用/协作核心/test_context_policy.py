import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from context_policy import compact_handoff, context_stats, memory_budget
from memory_flow import MemoryFlow
from task_dialogue import Turn, native_chat, render_attachment, task_context
from v6_store import V6Store


class ContextPolicyTests(unittest.TestCase):
    def setUp(self):
        for name in ("_init_version_control","_version_control_commit"):
            p = patch.object(MemoryFlow,name)
            p.start()
            self.addCleanup(p.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root/"proof.txt").write_text("fixture")
        self.store = V6Store(self.root)
        x = self.store.ledger.exchange
        self.task = x.enqueue("核对","检查清单",["proof.txt"],["核对日期"])["id"]
        self.full = "目标：检查记录。\n"+"常规检查完成。\n"*120+"阻塞：尚未验收。\n证据：proof.txt\n下一步：等审批。"
        x.task_handoff(self.task, self.full, 0, "demo")
        for title in ("abc","def"):
            entry = self.store.memory.append_event("user","import","fact",dict(title=title,body=title*180))
            self.store.memory.append_event("user","pin","fact",{},entry_id=entry["entry_id"])

    def turn(self, mode="auto", host="codex", question="继续", **kw):
        source = task_context(self.store,self.task,host,context_mode=mode)
        turn = Turn(self.store,self.task,host,"demo",question,source,**kw)
        if not turn.native:
            turn.bind("demo-"+host)
        return turn

    def stats(self, host="codex"):
        return context_stats(self.store,self.task,host)

    def test_auto_and_explicit_limits(self):
        self.assertEqual([memory_budget(dict(files=["x"]*n)) for n in (0,3,6)], [240,600,1200])
        self.assertEqual(memory_budget({}, "x"*600, dict(used=80,size=100)),240)
        self.assertEqual(memory_budget({}, "x"*600, dict(used=None,size=100)),1200)
        self.assertEqual(memory_budget({},remaining_chars=80),20)
        with self.assertRaises(ValueError):
            memory_budget({},remaining_chars=-1)
        with self.assertRaises(ValueError):
            self.turn("invalid")
        t = self.turn(question="原始问题"*160)
        self.assertIn("原始问题"*160,t.prompt)
        t.finish("completed")
        self.assertEqual(self.stats()["last_budget"],1200)
        self.assertEqual(self.turn().prompt,"继续")

    def test_compact_is_reversible_and_conservative(self):
        t = self.turn()
        h = json.loads(t.delta["handoff"])
        self.assertTrue(h["truncated"])
        self.assertLess(len(h["summary"]),600)
        self.assertIn(self.task,h["full"])
        for part in ("阻塞","等审批","证据","目标"):
            self.assertIn(part,h["summary"])
        self.assertIn("核对日期",t.prompt)
        self.assertEqual(sum(len(json.loads(v)["body"]) for k,v in t.delta.items() if k.startswith("memory/")),240)
        t.finish("completed")
        second = self.turn("full")
        self.assertEqual(json.loads(second.delta["handoff"])["summary"],self.full)
        second.finish("completed")
        with patch("task_dialogue.pinned_context",side_effect=AssertionError):
            third = self.turn("no_memory")
        self.assertEqual(len(third.removed),2)
        third.finish("completed")
        self.assertEqual(self.stats()["last_budget"],0)
        record = self.store.ledger.exchange.task_handoff(self.task)
        self.assertEqual(record["summary"],self.full)
        self.assertEqual(record["revision"],1)
        prose = "目标是核对。" + "记录一次常规结果。"*100 + "下一步等审批。"
        self.assertIn("等审批", compact_handoff(dict(summary=prose),self.task)["summary"])
        self.assertTrue(compact_handoff(dict(summary=prose),self.task)["truncated"])
        for text in ("禁止操作\n"*200,"一"*800,"证据：\n"+"x"*900):
            self.assertEqual(compact_handoff(dict(summary=text),self.task)["summary"],text)

    def test_peer_progress_and_stats_match_actual_render(self):
        reference = sent = 0
        def run(usage=None):
            nonlocal reference,sent
            source = task_context(self.store,self.task)
            reference += len(render_attachment("codex",source,[],False)[0].encode())
            t = self.turn()
            sent += len(t.prompt.encode())-len("继续".encode())
            if usage:
                with patch("task_dialogue.time.monotonic",return_value=t.started+0.038):
                    t.visible("ok")
            t.finish("completed",usage)
            return t
        run({"input_tokens":73})
        self.store = V6Store(self.root)
        with patch("context_policy.compact_handoff",side_effect=AssertionError):
            self.assertEqual(run().prompt,"继续")
            peer = self.turn("full","claude",question="PRIVATE-QUESTION")
            peer.visible("PRIVATE-ANSWER")
            peer.finish("completed")
            t = run()
            self.assertEqual(list(t.delta),["progress"])
            self.assertNotIn("PRIVATE",t.prompt)
        self.assertEqual(self.stats(),dict(rounds=3,reference_bytes=reference,sent_bytes=sent,
            shortened=1,reused=9,last_budget=240,input_tokens=73,reported=1,timed=1,first_ms=38))
        self.assertEqual(self.stats("claude")["rounds"],1)
        self.assertEqual(self.stats("gemini")["rounds"],0)
        self.store.ledger.exchange.task_handoff(self.task,"更新后的交接",1,"demo")
        self.assertIn("更新后的交接",self.turn().prompt)

    def test_incomplete_and_legacy_do_not_count(self):
        self.turn().finish("not_sent")
        Turn(self.store,self.task,"codex","demo","legacy",{}).finish("completed")
        t = self.turn()
        self.assertEqual(self.stats()["rounds"],0)
        t.finish("unknown")
        self.assertEqual(self.stats()["rounds"],0)
        with self.assertRaises(ValueError):
            self.turn()

    def test_fresh_scope_and_window(self):
        self.turn().finish("completed")
        second = self.turn(scope="different")
        self.assertIn("task",second.delta)
        second.finish("completed")
        with self.store.connect(write=True) as db:
            db.executemany("""INSERT INTO task_dialogue_turns
                (id,task,host,role,model,scope,native,status,question,answer,receipt,changed,usage)
                VALUES(?,?,'codex','chat','demo','','','not_sent','','','{}','[]','{}')""",
                [(str(i),self.task) for i in range(60)])
        self.assertEqual(self.stats()["rounds"],0)

    def test_native_entry_uses_mode(self):
        prompts = []
        def execute(selection,project,prompt,emit,cancel,**kw):
            prompts.append(prompt)
            kw["on_native_session"]("test-session")
            emit("stdout","ok")
            return dict(ok=True,usage={"input_tokens":14})
        s = self.store
        with patch.object(s,"hosts",return_value={}), patch.object(s,"_entries",return_value=[]), \
             patch.object(s,"gate_with_hosts",return_value={"allow":True}) as gate, \
             patch("v6_runner.StreamingExecutor",return_value=execute):
            native_chat(s,dict(task_id=self.task,host="codex",model="demo",text="检查",context_mode="no_memory"),
                        threading.Event())
        gate.assert_called_once_with({}, host="codex", model="demo", effort="medium", account_ref="default")
        self.assertNotIn("memory/",prompts[0])
        self.assertEqual(self.stats()["last_budget"],0)
        self.assertEqual(self.stats()["input_tokens"],14)
