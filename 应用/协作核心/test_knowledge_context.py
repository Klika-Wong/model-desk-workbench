import json
import unittest
from unittest.mock import Mock

from knowledge_answers import INSUFFICIENT
from knowledge_constraints import both_excluded
from knowledge_context import plan, table_lines, extract, recover_section, exact_table
from knowledge_evidence import read_evidence


def passage(title,body,n=0,path=None):
    return dict(title=title,text=body,path=path or title+".md",n=n,heading="")


class ContextTest(unittest.TestCase):
    def test_exact_table_pair(self):
        data=[dict(分区="城中",等级="优等",册数="84"),dict(分区="城中",等级="次等",册数="23")]
        self.assertIn("相差61",exact_table("城中优等与次等的册数相差多少",data))
        self.assertIn("合计107",exact_table("城中优等和城中次等册数合计多少",data))
        self.assertIsNone(exact_table("城中优等和次等售后记录",data))
        self.assertIsNone(exact_table("城中优等与次等册数合计多少",[data[0]]))

    def test_repair_requires_matching_unique_passage(self):
        text="错过轮值的工作人员须到门卫领取临时通行证，并且在退出时交还。"
        query="轮值人员到哪里领取临时通行证？"
        src=passage("签到说明",text)
        self.assertIn("[2]",recover_section(query,text,[(2,src)]))
        self.assertIsNone(recover_section(query,text,[(2,src),(3,src)]))
        self.assertIsNone(recover_section(query,"资料不足",[(2,src)]))
        self.assertIsNone(recover_section(query,"专车必须到展馆东侧登记。",[(2,src)]))

    def test_no_blanket_negative_from_missing_features(self):
        rows=[passage("铁杉店","店内禁止摄影。"),passage("桃花店","店内提供热水。")]
        self.assertIsNone(both_excluded("需要摄影和热水，哪些可选？",rows))
        rows[1]["text"]="店内没有热水。"
        self.assertIn("都不符合",both_excluded("需要摄影和热水，哪些可选？",rows))

    def test_constraint_veto(self):
        rows=[passage("光明基地","不能携带画架，可以寄存。"),passage("烛台广场","可带画架，周日休息。")]
        q="光明基地和烛台广场都能满足周日携带画架吗？"
        self.assertIn("都不符合",both_excluded(q,rows))
        rows[1]["text"]="可带画架，周六休息。"
        self.assertIsNone(both_excluded(q,rows))
        rows[1]["text"]="请携带画架。"
        self.assertIsNone(both_excluded(q,rows))
        rows[1]["text"]="没有画架。"
        self.assertIsNone(both_excluded("不需要画架的有哪些符合？",rows))

    def test_references_are_bounded(self):
        rows=[passage(t,"按《"+u+"》执行。") for t,u in
              zip(("一号馆","二号馆","三号馆","四号馆","五号馆"),
                  ("二号馆","三号馆","四号馆","五号馆","一号馆"))]
        ranked,count=plan(rows,[0],"一号馆")
        self.assertEqual((ranked,count),([0,1,2,3],4))
        rows[2]["text"]="查《一号馆》。"
        self.assertEqual(plan(rows,[0],"一号馆"),([0,1,2],3))
        rows.append(passage("二号馆","另一版本",path="duplicate"))
        self.assertEqual(plan(rows,[0],"一号馆"),([0],1))
        self.assertEqual(plan(rows,[],"一号馆"),([],0))

    def test_table_rows_have_names(self):
        body="|版本|季度|收入|支出|\n|---|---|---:|:---|\n|甲级|冬季|17|13|\n|甲级|夏季|9|11|"
        rows=table_lines(body,"甲级夏季支出")
        self.assertEqual(rows[0]["支出"],"11")
        gen=Mock(return_value={"response":json.dumps({"依据":"甲级夏季","行号":[2]})})
        ans=extract("ds7b-fast","甲级夏季支出",[passage("账目",body)],1,gen)
        self.assertIn("支出为11",ans)
        self.assertNotIn("支出为13",ans)
        gen.return_value={"response":json.dumps({"依据":"无","行号":[]})}
        self.assertEqual(extract("ds7b-fast","负责人",[passage("账目",body)],1,gen),INSUFFICIENT)

    def test_wrong_reference_fails(self):
        sources=[passage("档案"+str(i),"查下一册") for i in range(3)]
        bad=Mock(return_value=dict(response=json.dumps({"依据":"下一册","行号":[True]})))
        with self.assertRaises(ValueError):
            extract("ds7b-fast","档案查询",sources,3,bad)
        self.assertIsNone(extract("other","档案查询",sources,3,bad))
        self.assertEqual(bad.call_count,1)

    def test_section_locator(self):
        rows=[passage("租赁说明","## 通知\n请妥善保管。",0),passage("租赁说明","## 维修\n开裂时交给维修岗。",1)]
        self.assertEqual(plan(rows,[0,1],"租赁说明开裂时维修找谁？")[0][0],1)

    def test_grounded_rescue(self):
        src=[passage("收条规定","由领班签收。下次上班前带回。")]
        gen=Mock(return_value=dict(response=json.dumps(dict(所问属性="截止期限",原文短语="下次上班前",有效资料="无"))))
        got=read_evidence("ds7b-fast","谁签收，何时带回？",src,gen)
        self.assertIn("领班",got)
        gen.return_value=dict(response=json.dumps(dict(所问属性="截止期限",原文短语="下一周末",有效资料="无")))
        self.assertEqual(read_evidence("ds7b-fast","谁签收，何时带回？",src,gen),INSUFFICIENT)
