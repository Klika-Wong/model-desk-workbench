import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from knowledge_evidence import pair_kind, read_evidence
from knowledge_answers import INSUFFICIENT
from knowledge_library import KnowledgeLibrary


def note(title, text):
    return dict(path=title+".md", title=title, text="# "+title+"\n"+text)


def reply(ref="1", phrase="登记姓名", attribute="登记", **kwargs):
    data = dict(所问属性=attribute, 原文短语=phrase, 有效资料=ref, **kwargs)
    return dict(response=json.dumps(data, ensure_ascii=False), done_reason="stop")


class EvidenceTests(unittest.TestCase):
    def test_unknown_vs_neither(self):
        for first,second,expected in [
                ("不符合","不符合","两项都不符合"),
                ("符合","不符合","只有《茶室规则》"),
                ("不符合","符合","只有《寄存期限》"),
                ("符合","符合","两项都符合"),
                ("未知","符合",INSUFFICIENT)]:
            unknown=reply("无","无",第一项限制="未说明",第二项限制="未说明",结论="无")
            obj=dict(甲依据="登记姓名",甲判断=first,乙依据="保存到闭店",乙判断=second)
            gen=Mock(side_effect=[unknown,dict(response=json.dumps(obj))])
            got=read_evidence(self.model,"茶室规则和寄存期限哪些符合要求？",[self.a,self.c],gen)
            self.assertTrue(got.startswith(expected))
            self.assertEqual(gen.call_count,2)

    def test_no_retry_for_missing_single_fact(self):
        gen=Mock(return_value=reply("无","无"))
        self.assertEqual(read_evidence(self.model,"茶室规则需要多少押金？",[self.a,self.c],gen),INSUFFICIENT)
        self.assertEqual(gen.call_count,1)

    def setUp(self):
        self.a = note("茶室规则", "来访者先登记姓名，物品寄存按《竹架规则》执行。")
        self.b = note("竹架规则", "行李交给门卫，贵重物品随身带。")
        self.c = note("寄存期限", "行李只保存到闭店。")
        self.model = "ds7b-fast:latest"
        self.ask = "茶室规则要求来访者先做什么，行李给谁？"

    def test_link_and_ref(self):
        for ref in ("1", "12"):
            gen = Mock(return_value=reply(ref))
            result = read_evidence(self.model, self.ask, [self.a,self.b], gen)
            self.assertIn("登记姓名",result)
            self.assertIn("行李交给门卫",result)
            self.assertIn("[1]",result)
            self.assertIn("[2]",result)
            self.assertEqual(gen.call_count,1)
            self.assertFalse(gen.call_args.args[1]["think"])

    def test_shared_code(self):
        pair=[note("茶室", "调用 visit.id_mode"),note("标识", "visit.id_mode 按年重置")]
        self.assertEqual(pair_kind("茶室如何分配编号",pair),"link")
        self.assertEqual(pair_kind("visit.id_mode",pair),"auto")

    def test_decline_no_material(self):
        for ref,phrase in [("无","无"), ("1","无"), ("1","外星项目"), ("无","门卫")]:
            answer = read_evidence(self.model,"茶室的停车费？",[self.a,self.b],
                                   Mock(return_value=reply(ref,phrase,"停车费")))
            self.assertEqual(answer, INSUFFICIENT)

    def test_fix_mismatched_ref(self):
        gen=Mock(return_value=reply("2"))
        answer=read_evidence(self.model, "茶室先做什么？",[self.a,self.c],gen)
        self.assertIn("[1]",answer)
        self.assertNotIn("[2]",answer)

    def test_two_candidates(self):
        query="茶室规则和寄存期限哪个规定了保管时间？"
        result=reply("12","保存到闭店","保管时间",第一项限制="未说明",第二项限制="闭店",结论="寄存期限规定到闭店。")
        answer=read_evidence(self.model,query,[self.a,self.c],Mock(return_value=result))
        self.assertTrue(answer.startswith("寄存期限规定到闭店。"))
        self.assertIn("[2]",answer)
        bad=reply("12","保存到闭店","保管时间",第一项限制="未说明",第二项限制="闭店",结论="无法判断")
        self.assertEqual(read_evidence(self.model,query,[self.a,self.c],Mock(return_value=bad)), INSUFFICIENT)

    def test_routing_and_failure(self):
        for model,q,items in [("other","登记",[self.a]),(self.model,"汇总所有",[self.a]),
                              (self.model,"登记",[note("细则","正文"*110)]),
                              (self.model,"登记",[]),(self.model,"计算合计",[self.a])]:
            gen=Mock()
            self.assertIsNone(read_evidence(model,q,items,gen))
            gen.assert_not_called()
        for raw in (dict(done_reason="length"), dict(response="{}"), reply("3")):
            with self.assertRaises(ValueError):
                read_evidence(self.model,self.ask,[self.a],Mock(return_value=raw))

    def test_actual_dispatch_preserves_sources_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib=KnowledgeLibrary(tmp)
            folder=Path(tmp)/"个人知识库"
            folder.mkdir()
            (folder/"x.md").write_text(self.a["text"],encoding="utf8")
            lib.dispatch("POST","settings",dict(folder=str(folder),allMarkdown=True,model=self.model))
            with patch("knowledge_library.ollama",return_value=dict(response="bad")):
                got=lib.dispatch("POST","ask",dict(query=self.ask))
            self.assertEqual(got["answer"],"")
            self.assertIn("模型",got["warning"])
            self.assertEqual(got["sources"][0]["path"],"x.md")
