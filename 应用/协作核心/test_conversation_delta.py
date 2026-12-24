"""Native history may replace repeated text only when its full receipt is valid."""
import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from context_policy import TaskBlocks
from task_dialogue import Turn, encode
from v6_store import V6Store


class ConversationDeltaTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("context_policy.REUSE_REVISION", True))
        self.enterContext(patch("context_policy.REUSE_REVIEW", True))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = V6Store(self.root, hosts_override={})
        self.body = "验收记录包含全部约束，缺失不可通过。\n" * 21
        self.summary = "提交证明仅用于复核，必须检查明细。" * 23
        self.evidence = "独立核验未通过，请勿继续。"

    def send(self, rev=1, peer=None, *, status="completed", author="author", text=None,
             progress=None, mode="auto", task="task", model="fixture", host="codex",
             usage=None, native="", scope="read-only", goal="goal", question="继续"):
        b = TaskBlocks({}, mode, usage)
        p = dict(state="blocked", summary=self.summary, independent_evidence=self.evidence,
                 summary_truncated=True, pending_handoff="verify")
        if peer:
            p["other_hosts"] = [dict(host="claude", status="unknown", seq=peer)]
        p.update(progress or {})
        b.update(task=encode(dict(goal=goal)), progress=encode(p),
                 handoff=encode(dict(author=author, summary=self.body if text is None else text, revision=rev)))
        t = Turn(self.store, task, host, model, question, b, scope=scope, native=native)
        if not t.native:
            t.bind("session")
        t.finish(status)
        return t

    def test_republished_revision_and_peer_only_update_after_restart(self):
        self.send()
        self.store = V6Store(self.root, hosts_override={})
        self.assertEqual(self.send().prompt, "继续")
        t = self.send(2, 3)
        self.assertEqual(json.loads(t.delta["handoff"])["summary"], self.body)
        self.assertEqual(json.loads(t.delta["progress"])["summary"], self.summary)
        for value in ("正文与上版相同", "沿用上轮未变字段", "blocked", "unknown", "claude",
                      "summary_truncated", "verify", "pending/unknown"):
            self.assertIn(value, t.prompt)
        self.assertNotIn("验收记录", t.prompt)
        self.assertNotIn(self.summary, t.prompt)
        self.assertEqual(self.send(2, 3).prompt, "继续")
        self.assertIn("上版不变本次追加", self.send(3, 4, text=self.body+"\n新增").prompt)
        self.send(4, 5, text=self.body+"\n新增")
        full = self.send(5, 6, text=self.body+"\n新增")
        self.assertIn("验收记录", full.prompt)
        self.assertIn(self.summary, full.prompt)

    @patch("context_policy.FOCUS_REVIEW", True)
    @patch("context_policy.REUSE_REVIEW", False)
    def test_numbered_review(self):
        summary = "\n".join(f"编号{i:02d}提交码S{i}保持完整" for i in range(30))
        evidence = summary.replace("提交码S","未通过E")
        p = dict(summary=summary, independent_evidence=evidence, summary_truncated=False)
        q = "请返回编号03的提交码及核验码，如 S00000|E00000|review|none"
        self.send(progress=p)
        for peer in range(1,4):
            t = self.send(progress=p, question=q, peer=peer)
            for word in ("原文未变本题摘录","提交码S3保持完整","未通过E3保持完整",
                         "blocked","unknown","verify"):
                self.assertIn(word,t.prompt)
            self.assertNotIn("编号02",t.prompt)
            self.assertEqual(json.loads(t.delta["progress"])["summary"],summary)
        self.assertIn("编号02", self.send(progress=p,question=q,peer=4).prompt)
        for i,query in enumerate(("编号03和编号02","编号03-04","02与编号03","编号55","valid03",
                                  "编号03及其余条目","全部编号03","编号03A","编号03.2","继续")):
            with self.subTest(query=query):
                self.send(task=str(i),progress=p)
                t=self.send(task=str(i),progress=p,question=query,peer=1)
                self.assertIn("提交码S2保持完整",t.prompt)
        for i,change in enumerate([dict(summary_truncated=True),dict(independent_evidence_truncated=True),
                                   dict(summary=summary+"\n编号03重复"),dict(summary="表头\n"+summary),
                                   dict(independent_evidence=evidence.replace("编号03","编号33")),
                                   dict(independent_evidence="")]):
            task="bad"+str(i)
            self.send(task=task,progress=dict(p,**change))
            self.assertIn("编号02",self.send(task=task,progress=dict(p,**change),question=q,peer=1).prompt)
        with patch("context_policy.FOCUS_REVIEW",False):
            self.assertIn("编号02",self.send(progress=p,question=q,peer=5).prompt)
        self.assertIn("编号02",self.send(progress=dict(p,state="accepted"),question=q,peer=6).prompt)

    def test_review_changes_are_never_suppressed(self):
        for i, change in enumerate([dict(state="accepted"),dict(independent_evidence="changed"),
                                     dict(summary_truncated=False),dict(pending_handoff="new"),
                                     dict(summary=self.summary+"new")]):
            with self.subTest(change=change):
                self.send(task=str(i))
                self.assertIn(self.summary, self.send(peer=2,task=str(i),progress=change).prompt)
        self.send(peer=1)
        self.assertIn(self.summary, self.send().prompt)

    def test_never_cross_context_boundaries(self):
        cases = [dict(mode="full"),dict(mode="light"),dict(mode="no_memory"),
                 dict(native="another"),dict(model="other"),dict(scope="other"),
                 dict(goal="new"),dict(usage={"used":88,"size":100})]
        for i, change in enumerate(cases):
            with self.subTest(change=change):
                self.send(task=str(i))
                t = self.send(2, 2, task=str(i), **change)
                self.assertIn(self.summary, t.prompt)
                self.assertIn("验收记录", t.prompt)
        self.send(status="reconciled")
        t = self.send(2, 2)
        self.assertIn(self.summary, t.prompt)
        self.assertIn("验收记录", t.prompt)

    def test_revision_same_length_edit_author_gap(self):
        self.send()
        self.assertIn("验收记录",self.send(2,text=self.body.replace("全部","部分",1)).prompt)
        self.assertIn("验收记录",self.send(3,author="other").prompt)
        self.assertIn("验收记录",self.send(5,author="other").prompt)

    def test_switches_are_independent_and_append_is_always_available(self):
        for n, (rev, review) in enumerate([(False, False), (True, False), (False, True)]):
            with patch("context_policy.REUSE_REVISION", rev), patch("context_policy.REUSE_REVIEW", review):
                self.send(task=str(n))
                t = self.send(2, 1, task=str(n))
                self.assertEqual("正文与上版相同" in t.prompt, rev)
                self.assertEqual("沿用上轮未变字段" in t.prompt, review)
                self.assertEqual(self.summary in t.prompt, not review)
                self.assertEqual("验收记录" in t.prompt, not rev)
                self.assertIn("上版不变本次追加", self.send(3, 2, task=str(n), text=self.body+"\n新增").prompt)

    def test_other_hosts_unchanged(self):
        for h in ("claude","opencode","workbuddy","gemini","antigravity"):
            self.send(host=h)
            t = self.send(2,2,host=h)
            self.assertIn(self.summary,t.prompt)
            self.assertIn("验收记录",t.prompt)

