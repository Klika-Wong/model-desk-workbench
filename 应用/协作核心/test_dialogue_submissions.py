"""Explicit retries replay only a completed receipt for the same immutable request."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from task_dialogue import native_chat, rows
from v6_store import V6Store
from v6_runner import StreamingExecutor


class DialogueSubmissions(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name).resolve()
        self.reopen()
        (self.path/"proof.txt").write_text("test")
        task=self.store.ledger.exchange.enqueue("test","goal",["proof.txt"],["ok"])["id"]
        self.data=dict(task_id=task,host="codex",model="fixture",text="question",context_mode="auto",
                       submission_id="case-one-request-0001")
        self.calls=[]
        self.prompts=[]
        self.store.upsert_model(dict(host="codex",model="fixture",enabled=True))
        self.store.upsert_model(dict(host="gemini",model="fixture",enabled=True))
        self.mode="ok"
        hook=patch.object(StreamingExecutor,"__call__",side_effect=self.execute)
        hook.start()
        self.addCleanup(hook.stop)

    def reopen(self):
        self.store=V6Store(self.path,hosts_override={"codex":True,"gemini":True})

    def execute(self,selection,project,prompt,emit,cancel,**kw):
        if self.mode=="before":
            raise ValueError("not sent")
        kw["on_dispatch"]()
        self.calls.append(kw["resume_id"])
        self.prompts.append(prompt)
        kw["on_native_session"]("original")
        if self.mode=="after":
            raise ValueError("unknown")
        emit("stdout","answer")
        return dict(ok=True,actual_model="verified",model_source="native_session",usage={"input_tokens":11})

    def send(self,**changes):
        return native_chat(self.store,{**self.data,**changes},threading.Event())

    def test_replay_after_restart_and_legitimate_new_question(self):
        r=self.send()
        self.reopen()
        self.assertEqual(r,self.send())
        self.assertEqual(self.calls,[""])
        second=self.send(submission_id="case-one-request-0002")
        self.assertNotEqual(second["turn_id"],r["turn_id"])
        self.assertEqual(self.send(),r)
        self.send(submission_id=None)
        self.assertEqual(self.calls,["","original","original"])
        self.assertEqual(len(rows(self.store,self.data["task_id"],"codex")),3)
        self.assertEqual(len(self.store.ledger.export()["calls"]),3)

    def test_retry_cannot_change_cache_prefix(self):
        first=self.send()
        self.assertNotIn(self.data["submission_id"],self.prompts[0])
        self.assertEqual(self.send(),first)
        self.reopen()
        self.send(text="follow up",submission_id="case-one-request-0002")
        self.assertEqual(self.calls,["","original"])
        self.assertEqual(self.prompts[1],"follow up")

    def test_duplicate_during_delivery(self):
        original=self.execute
        def overlap(*args,**kwargs):
            with self.assertRaises(ValueError):
                self.send()
            return original(*args,**kwargs)
        with patch.object(StreamingExecutor,"__call__",side_effect=overlap):
            self.send()
        self.assertEqual(self.calls,[""])

    def test_bound_to_payload(self):
        self.send()
        for change in [dict(model="other"),dict(host="gemini"),dict(context_mode="full"),
                       dict(text="different"),dict(task_id="other"),dict(submission_id="short")]:
            with self.assertRaises(ValueError):
                self.send(**change)
        self.assertEqual(len(self.calls),1)

    def test_unknown_never_resent_before_or_after_reconciliation(self):
        self.mode="after"
        with self.assertRaisesRegex(ValueError,"unknown"):
            self.send()
        self.mode="ok"
        with self.assertRaises(ValueError):
            self.send()
        item=rows(self.store,self.data["task_id"],"codex")[-1]
        self.send(action="reconcile",turn_id=item["id"])
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(len(self.calls),1)

    def test_not_sent_retry(self):
        self.mode="before"
        with self.assertRaisesRegex(ValueError,"not sent"):
            self.send()
        self.mode="ok"
        self.assertEqual(self.send(),self.send())
        self.assertEqual(len(self.calls),1)

    def test_gemini_receipt_exact(self):
        with patch("harness_keys.session_scope",return_value=""):
            r=self.send(host="gemini")
            self.assertEqual(r,self.send(host="gemini"))
            self.assertEqual(r["actual_model"],"verified")
            self.assertEqual(len(self.calls),1)

