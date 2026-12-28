"""Connection errors, native accounting and lossless initial context."""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import codex_retry
import codex_warm
import context_policy
from task_dialogue import Turn, encode
from test_codex_warm import Pipe
from v6_store import V6Store
import v6_runner as vr


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, WORKBENCH_CODEX_RETRY_GUARD="1"))
        self.guard = codex_retry.RetryGuard()
        self.error = dict(turnId="turn",willRetry=True,
                          error=dict(codexErrorInfo={"responseStreamDisconnected":{}}))

    def test_recovered_sequences_and_stall(self):
        for sequence in ((58.91,64.12,74.27,80.14,86.61,122.60), (78.40,111.42)):
            self.guard.reset()
            self.assertFalse(any(self.guard.retry(t) for t in sequence))
        self.guard.reset()
        self.assertFalse(self.guard.retry(1))
        self.assertFalse(self.guard.retry(90))
        self.assertTrue(self.guard.retry(91))

    def test_no_timeout_on_silence_or_progress(self):
        for event in ("item/started","item/completed","item/agentMessage/delta",
                      "item/reasoning/textDelta","item/reasoning/summaryTextDelta"):
            self.guard.reset()
            self.guard.retry(0)
            self.guard.retry(70)
            self.assertFalse(self.guard.app_event(event,dict(turnId="turn"),"turn"))
            self.assertFalse(self.guard.retry(1900))
        self.assertFalse(self.guard.app_event("error", self.error, "other"))
        self.assertFalse(self.guard.app_event("error",dict(self.error,willRetry=False),"turn"))
        self.assertFalse(self.guard.app_event("error",dict(self.error,error={}),"turn"))
        self.assertEqual(self.guard.count,0)

    def test_disabled(self):
        with patch.dict(os.environ,WORKBENCH_CODEX_RETRY_GUARD="0"):
            guard=codex_retry.RetryGuard()
            self.assertFalse(any(guard.retry(t) for t in (0, 200, 400)))

    def test_stalled_worker_keeps_partial_usage_and_never_replays(self):
        class RetryPipe(Pipe):
            def write(self, text):
                super().write(text)
                if json.loads(text).get("method")=="turn/start":
                    self.push(dict(method="thread/tokenUsage/updated",
                                   params=dict(turnId="1", tokenUsage=dict(total=dict(
                                       inputTokens=123,outputTokens=7,cachedInputTokens=100)))))
                    for _ in range(3):
                        self.push(dict(method="error",params=dict(error,turnId="1")))
        error=self.error
        pipe=RetryPipe()
        pipe.mode="timeout"
        codex_warm.shutdown()
        self.addCleanup(codex_warm.shutdown)
        dispatch=Mock()
        with tempfile.TemporaryDirectory() as folder, patch.object(vr,"_spawn",return_value=pipe), \
             patch.object(vr,"_readers",return_value=(pipe.events,[])), patch.object(vr,"kill_process_tree") as kill, \
             patch.object(codex_retry,"time") as clock:
            clock.monotonic.side_effect=[10,90,101]
            result=codex_warm.chat("codex.exe",Path(folder),{},"mcp_servers={}","demo","medium",
                                 "","test",Mock(),threading.Event(),Mock(),dispatch,None,None)
        self.assertTrue(result["result_unknown"] and result["retry_stalled"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["usage"]["input_tokens"],123)
        self.assertIsNone(codex_warm._idle)
        self.assertEqual(pipe.sent,1)
        dispatch.assert_called_once()
        kill.assert_called_once()

    def test_exec_reconnect(self):
        import sys
        script = ("import json\n"
                  "print(json.dumps({'type':'thread.started','thread_id':'own'}))\n"
                  "for i in range(3):print(json.dumps({'type':'error','message':'Reconnecting...'}))\n"
                  "print(json.dumps({'type':'item.completed','item':{'id':'a','type':'agent_message','text':'ok'}}))\n"
                  "print(json.dumps({'type':'turn.completed','usage':{'input_tokens':23,'output_tokens':2}}))")
        original = vr._spawn
        def spawn(cmd,cwd,env):
            return original([sys.executable,"-u","-c",script],cwd)
        for end,success in [(20,True),(95,False)]:
            with tempfile.TemporaryDirectory() as directory, patch("codex_cli.executable",return_value="fixture"), \
                 patch.object(vr,"_spawn",side_effect=spawn) as calls,patch.object(codex_retry,"time") as clock:
                clock.monotonic.side_effect=[1,5,end]
                r=vr.StreamingExecutor()(dict(host="codex",model="demo",effort="medium"),
                         Path(directory),"query",Mock(),threading.Event(),read_only=True,
                         project_chat=True,prepared_context=True,on_dispatch=Mock(),on_native_session=Mock())
            self.assertEqual(r["ok"],success)
            self.assertEqual(r["result_unknown"],not success)
            self.assertEqual(r["retry_stalled"],not success)
            self.assertEqual(calls.call_count,1)


class InitialContextTests(unittest.TestCase):
    def setUp(self):
        self.store=V6Store(Path(self.enterContext(tempfile.TemporaryDirectory())),hosts_override={})
        self.enterContext(patch.object(context_policy,"FIRST_CONTEXT",True))
        self.summary="项目证据未通过，禁止发布。"*24

    def send(self,key, mode="auto", host="codex", role="chat", progress=None, native="", usage=None):
        b=context_policy.TaskBlocks({},mode,usage)
        p=dict(state="blocked",summary=self.summary,independent_evidence="证据不同",pending_handoff="待交接")
        p.update(progress or {})
        b.update(task=encode({"goal":"goal"}),progress=encode(p),
                 handoff=encode(dict(revision=1,author="agent",summary=self.summary)))
        return Turn(self.store,key,host,"demo","question",b,role=role,native=native)

    def test_exact_repeat_keeps_full_receipt_and_followup(self):
        t=self.send("t")
        self.assertEqual(t.prompt.count(self.summary),1)
        for part in ("blocked","progress.summary","证据不同","revision","author","待交接"):
            self.assertIn(part,t.prompt)
        for k in ["progress","handoff"]:
            self.assertEqual(json.loads(t.delta[k])["summary"],self.summary)
        t.bind("session")
        t.finish("completed")
        with self.store.connect() as db:
            m=json.loads(db.execute("SELECT context_metrics FROM task_dialogue_turns WHERE id=?",(t.id,)).fetchone()[0])
        self.assertLess(m["sent_bytes"],m["reference_bytes"])
        later=self.send("t")
        self.assertEqual(later.prompt,"question")

    def test_fallbacks(self):
        for i,kwargs in enumerate([dict(mode="full"),dict(mode="light"),dict(mode="no_memory"),
                dict(host="claude"),dict(role="review"),dict(native="existing"),
                dict(usage={"used":80,"size":100}),dict(progress={"state":"pending"}),
                dict(progress={"summary_truncated":True}),dict(progress={"summary":self.summary+" "})]):
            with self.subTest(i=i):
                t=self.send(str(i),**kwargs)
                self.assertNotIn("summary同本轮原文",t.prompt)
                self.assertIn(self.summary,t.prompt)
        with patch.object(context_policy,"FIRST_CONTEXT",False):
            self.assertEqual(self.send("full").prompt.count(self.summary),2)

class DispatchTests(unittest.TestCase):
    def test_unknown_is_not_redispatched(self):
        from task_dialogue import native_chat
        from memory_flow import MemoryFlow
        with tempfile.TemporaryDirectory() as d, patch.object(MemoryFlow,"_init_version_control"), \
                patch.object(MemoryFlow,"_version_control_commit"):
            folder=Path(d)
            (folder/"proof.txt").write_text("demo")
            store=V6Store(folder,hosts_override={"codex":True})
            store.upsert_model(dict(host="codex",model="demo",default_effort="medium",enabled=True))
            task=store.ledger.exchange.enqueue("review","goal",["proof.txt"],["check"])["id"]
            params=dict(task_id=task,host="codex",model="demo",text="read")
            def run(*args,**kw):
                kw["on_native_session"]("session")
                kw["on_dispatch"]()
                return dict(ok=False,result_unknown=True,retry_stalled=True,usage={"input_tokens":137})
            with patch.object(store,"hosts",return_value={}), patch.object(store,"gate_with_hosts",return_value={"allow":True}), \
                 patch("v6_runner.StreamingExecutor",return_value=Mock(side_effect=run)) as executor:
                with self.assertRaisesRegex(ValueError,"结果未知"):
                    native_chat(store,params,threading.Event())
                with self.assertRaisesRegex(ValueError,"结果未知"):
                    native_chat(store,params,threading.Event())
                self.assertEqual(executor.return_value.call_count,1)
                with store.connect() as db:
                    r=db.execute("SELECT status,usage FROM task_dialogue_turns WHERE task=?",(task,)).fetchone()
                self.assertEqual(r[0],"unknown")
                self.assertEqual(json.loads(r[1])["input_tokens"],137)
