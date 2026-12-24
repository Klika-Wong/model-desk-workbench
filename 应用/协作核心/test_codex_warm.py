"""Codex project chat lifecycle and fail-closed receipt tests, no model calls."""
import json
import os
import queue
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import codex_cli
import codex_warm as warm
import v6_runner as vr

SID="11111111-1111-4111-8111-111111111111"


class Pipe:
    def __init__(self):
        self.stdin = self
        self.events = queue.Queue()
        self.sent = 0
        self.dead = False
        self.mode = "normal"
        self.closed = False

    def poll(self):
        return 1 if self.dead else None

    def flush(self):
        pass

    def close(self):
        self.closed = True

    def push(self, event):
        self.events.put(("stdout", json.dumps(event)))

    def write(self, msg):
        data = json.loads(msg)
        def reply(result):
            self.push(dict(id=data["id"], result=result))

        def notice(name, **kw):
            self.push(dict(method=name, params=dict(threadId=SID, **kw)))

        if data.get("method")=="initialize":
            reply({})
        if data.get("method")=="thread/start":
            p=data['params']
            reply(dict(thread=dict(id=SID),cwd=p["cwd"],model=p["model"],approvalPolicy="never",
                       sandbox=dict(type="workspaceWrite" if self.mode=="unsafe" else "readOnly"),
                       reasoningEffort="medium"))
        if data.get("method")!="turn/start":
            return
        self.sent+=1
        tid=str(self.sent)
        reply(dict(turn=dict(id=tid)))
        if self.mode=="request":
            self.push(dict(method="item/commandExecution/requestApproval",id=18))
            return
        if self.mode=="drop":
            self.events.put(("stdout",None))
            return
        if self.mode=="timeout":
            return
        notice("item/completed",turnId=tid,item=dict(type="agentMessage",text="ok"))
        notice("thread/tokenUsage/updated",turnId=tid,tokenUsage=dict(total=dict(
            inputTokens=101*self.sent,cachedInputTokens=100*(self.sent-1),
            outputTokens=3*self.sent,cacheWriteInputTokens=0)))
        notice("turn/completed",turn=dict(id="bad" if self.mode=="wrong" else tid,
                status="failed" if self.mode=="failed" else "completed"))


class WorkerTests(unittest.TestCase):
    def setUp(self):
        warm.shutdown()
        self.addCleanup(warm.shutdown)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.proc=Pipe()
        self.spawn=self.enterContext(patch.object(vr,"_spawn",return_value=self.proc))
        self.enterContext(patch.object(vr,"_readers",return_value=(self.proc.events,[])))
        self.kill=self.enterContext(patch.object(vr,"kill_process_tree"))
        self.before=self.enterContext(patch.object(vr,"codex_usage_before_resume",
            return_value=dict(input_tokens=101,output_tokens=3,cache_read_tokens=0,cache_write_tokens=None)))
        self.dispatch=Mock()
        self.bind=Mock()
        self.cancel=threading.Event()

    def tearDown(self):
        warm.shutdown()

    def call(self,sid="",model="fixture"):
        return warm.chat("codex.exe",self.root,{},"mcp_servers={}",model,"medium",sid,"hello",
                         Mock(),self.cancel,self.bind,self.dispatch,None,None)

    def test_resume_real_delta_and_cache_write_normalization(self):
        self.assertTrue(self.call()['ok'])
        result=self.call(SID)
        self.assertEqual(self.spawn.call_count,1)
        self.assertEqual(self.dispatch.call_count,2)
        self.assertEqual(result["usage"]["cache_read_tokens"],100)
        self.assertEqual(result["usage"]["input_tokens"],101)
        self.assertEqual(result['output'],"ok")
        self.assertEqual(self.proc.sent,2)
        warm.shutdown()
        self.assertTrue(self.proc.closed)
        self.kill.assert_called_once()
        self.assertIsNone(self.call(SID))

    def test_external_turn_disables_reuse(self):
        self.call()
        self.before.return_value["output_tokens"]=7
        self.assertIsNone(self.call(SID))
        self.assertEqual(self.proc.sent,1)

    def test_config_or_session_changes(self):
        self.call()
        self.assertIsNone(self.call("another"))
        (self.root/"AGENTS.md").write_text("Different instructions",encoding="utf8")
        self.assertIsNone(self.call(SID))
        self.assertEqual(self.proc.sent,1)

    def test_idle_and_dead(self):
        self.call()
        worker=warm._idle
        warm.shutdown(object())
        self.assertIs(warm._idle,worker)
        self.proc.dead=True
        self.assertIsNone(self.call(SID))
        self.assertTrue(self.proc.closed)

    def test_failed_guard_before_dispatch(self):
        self.proc.mode="unsafe"
        self.assertIsNone(self.call())
        self.assertEqual(self.proc.sent,0)
        self.dispatch.assert_not_called()
        self.bind.assert_not_called()

    def test_no_replay_after_start(self):
        for mode in ("failed","wrong","drop","request"):
            with self.subTest(mode=mode):
                self.proc.mode=mode
                count=self.proc.sent
                with self.assertRaises(RuntimeError):
                    self.call()
                self.assertEqual(self.proc.sent, count+1)
                self.assertIsNone(warm._idle)
                self.assertIsNone(self.call(SID))

    def test_cancel_before_dispatch(self):
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            self.call()
        self.spawn.assert_not_called()

    def test_deadline_after_dispatch_no_duplicate(self):
        self.proc.mode="timeout"
        with patch.object(warm.Worker,"receive",autospec=True,side_effect=(
             [dict(id=1,result={}),dict(id=2,result=dict(thread=dict(id=SID),model="fixture",
                  cwd=str(self.root),approvalPolicy="never",reasoningEffort="medium",
                  sandbox=dict(type="readOnly"))),dict(id=3,result=dict(turn=dict(id="1"))),TimeoutError()])):
            with self.assertRaises(TimeoutError):
                self.call()
        self.assertEqual(self.proc.sent,1)
        self.kill.assert_called_once()
        self.assertIsNone(warm._idle)

    def test_custom_launcher_and_missing_package_are_preserved(self):
        for name in ("codex.cmd","codex.exe"):
            p=self.root/name
            p.write_text("fixture")
            env={"CUSTOM":"yes"}
            self.assertEqual(codex_cli.stream_launch(str(p),env),(str(p),env))

    def test_short_chat_keeps_regular_launcher_by_default(self):
        with patch.dict(os.environ,WORKBENCH_CODEX_WARM="auto",WORKBENCH_CODEX_NATIVE="auto"), \
                patch("codex_cli.executable",return_value="codex.cmd"), \
                patch("codex_cli.stream_launch") as direct, \
                patch("workbench_health.guard_codex"),patch.object(vr,"_spawn",side_effect=ValueError("stop")):
            with self.assertRaisesRegex(ValueError,"stop"):
                vr.StreamingExecutor()(dict(host="codex",model="fixture",effort="medium"),
                    self.root,"message",Mock(),self.cancel,read_only=True,prepared_context=True,
                    project_chat=True,on_dispatch=self.dispatch,on_native_session=self.bind)
            direct.assert_not_called()

