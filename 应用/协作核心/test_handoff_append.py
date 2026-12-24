"""Regression tests for exact-prefix handoff updates and cache boundaries."""
from pathlib import Path
import tempfile
import unittest
import json
from task_dialogue import Turn, encode
from context_policy import TaskBlocks
from v6_store import V6Store


class HandoffAppend(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = V6Store(self.root,hosts_override={})
        self.body = "验收：保留仓位和初始记录。\n"*23

    def send(self,rev,content,*,task="main",author="one",host="codex",model="fixture",
             mode="auto",usage=None,native="",status="completed",scope="read-only",goal="ok"):
        b=TaskBlocks({},mode,usage)
        b.update(task=encode({"goal":goal}),progress=encode({"state":"review"}),
                 handoff=encode(dict(summary=content,revision=rev,author=author)))
        t=Turn(self.store,task,host,model,"继续",b,native=native,scope=scope)
        if not t.native:
            t.bind("session")
        t.finish(status)
        return t

    def test_append_survives_restart_and_plain_followup(self):
        a=self.send(1,self.body)
        self.assertIn("初始记录",a.prompt)
        self.store=V6Store(self.root)
        self.assertEqual(self.send(1,self.body).prompt,"继续")
        text=self.body+"\n下一步：核对编号"
        b=self.send(2,text)
        self.assertNotIn("初始记录",b.prompt)
        self.assertIn("核对编号",b.prompt)
        self.assertEqual(json.loads(b.delta["handoff"])["summary"],text)
        self.assertEqual(self.send(2,text).prompt,"继续")
        for rev in (3,4):
            text+="\n检查"+str(rev)
            self.assertNotIn("初始记录",self.send(rev,text).prompt)
        self.assertIn("初始记录",self.send(5,text+"\n下一步").prompt)

    def test_resend_on_any_uncertainty(self):
        for n,change in enumerate([dict(native="other"),dict(model="other"),dict(scope="changed"),
                                   dict(mode="full"),dict(mode="light"),dict(author="other"),dict(goal="other"),
                                   dict(usage={"used":88,"size":100})]):
            with self.subTest(change):
                key=str(n)
                self.send(1,self.body,task=key)
                self.assertIn("初始记录",self.send(2,self.body+"\n新增",task=key,**change).prompt)
        self.send(1,self.body,status="reconciled")
        self.assertIn("初始记录",self.send(2,self.body+"\n追加").prompt)
        self.assertIn("初始记录",self.send(3,self.body.replace("保留","改变",1)+"\n追加\n新行").prompt)
        self.assertIn("初始记录",self.send(5,self.body.replace("保留","改变",1)+"\n追加\n新行\n新").prompt)

    def test_other_hosts_and_truncated_previews(self):
        for host in ("claude","workbuddy","opencode","antigravity","gemini"):
            self.send(1,self.body,host=host)
            self.assertIn("初始记录",self.send(2,self.body+"\n追加",host=host).prompt)
        body="目标：留存初始记录\n"+"历史记录\n"*250+"下一步：复核"
        self.send(1,body)
        self.assertIn("初始记录",self.send(2,body+"\n验收：等待").prompt)

