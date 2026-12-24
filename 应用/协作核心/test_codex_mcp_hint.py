"""MCP schema hints and progress isolation, without network or a model."""
import os
import unittest
from unittest.mock import Mock, patch

import codex_warm as warm


class ReadHintTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, WORKBENCH_CODEX_MCP_COMPACT="0"))
        self.tool = dict(name="read_value", description="do not echo",
                         inputSchema=self.schema("key"), outputSchema=self.schema("result"))
        self.row = dict(name="sample", tools={"read_value":self.tool})
        self.page = dict(data=[self.row])

    @staticmethod
    def schema(key):
        return dict(type="object", properties={key:dict(type="string")}, required=[key])

    def hint(self, question="从 sample 调用 read_value 参数 key"):
        return warm._read_hint(self.page,"sample",question)

    def test_explicit_single_reader(self):
        hint = self.hint()
        self.assertIn("tools.mcp__sample__read_value",hint)
        self.assertNotIn("do not echo",hint)
        for question in ("sample read_value", "sample key", "sample2 read_value key",
                         "sample read_value key_name", "other.sample read_value key",
                         "看看进度\n\n[工作台上下文变化]\nsample read_value key"):
            self.assertEqual(self.hint(question),"")
        for schema in (True, [], {"properties":3}, self.schema("other"),
                       dict(self.schema("key"),required=[]),
                       dict(self.schema("key"),properties={"key":{"type":"string","enum":["x"]}})):
            with patch.dict(self.tool,inputSchema=schema):
                self.assertEqual(self.hint(),"")

    def test_ambiguous_or_untrusted(self):
        with patch.dict(self.page,nextCursor="more"):
            self.assertEqual(self.hint(),"")
        with patch.dict(self.row,toolsError="unavailable"):
            self.assertEqual(self.hint(),"")
        with patch.dict(self.row["tools"],other=self.tool):
            self.assertEqual(self.hint(),"")
        for name in ("bad__name","a.b","x();","x-y","123","\n"):
            with patch.dict(self.tool,name=name),patch.dict(self.row,tools={name:self.tool}):
                self.assertEqual(self.hint(f"sample {name} key"),"")

    def test_compact_only_for_scalar(self):
        full = self.hint()
        with patch.dict(os.environ, WORKBENCH_CODEX_MCP_COMPACT="1"):
            short = self.hint()
            self.assertIn("structuredContent.result",short)
            self.assertLess(len(short.encode()),len(full.encode()))
            for out in (None,False,self.schema("status"),dict(self.schema("result"),required=[]),
                        dict(self.schema("result"),properties={"result":{"type":"integer"}}),
                        dict(self.schema("result"),properties={"result":{"type":"string"},"warning":{}})):
                with patch.dict(self.tool,outputSchema=out):
                    self.assertEqual(self.hint(),full)


class MessageTests(unittest.TestCase):
    def drive(self, phases):
        worker = warm.Worker.__new__(warm.Worker)
        worker.ident = "thread"
        worker.log = worker.total = None
        worker.cancel = Mock()
        worker.cancel.is_set.return_value = False
        worker.proc = Mock()
        worker.proc.poll.return_value = None
        worker.rpc = Mock(return_value=dict(turn=dict(id="t")))
        events = [dict(method="item/completed", params=dict(turnId="t",item=dict(
            type="agentMessage",phase=phase,text=text))) for phase,text in phases]
        events.append(dict(method="turn/completed",params=dict(turn=dict(id="t",status="completed"))))
        worker.receive = Mock(side_effect=events)
        self.messages = []
        return worker.run("query","model","medium",lambda *args:self.messages.append(args),None,None)

    def test_interim_not_in_answer(self):
        r = self.drive([("commentary","checking"),("final_answer","value")])
        self.assertEqual(r["output"],"value")
        self.assertEqual(self.messages,[("progress","checking"),("stdout","value")])

    def test_interim_only_is_incomplete(self):
        with self.assertRaisesRegex(RuntimeError,"缺少有效回答"):
            self.drive([("commentary","checking")])

    def test_legacy_unphased_text_is_preserved(self):
        self.assertEqual(self.drive([(None,"one"),(None,"two")])["output"],"onetwo")
