import json
import unittest
from unittest.mock import Mock

from knowledge_answers import INSUFFICIENT
from knowledge_context import extract
from knowledge_verify import grid, resolve, unproven, locate_section, missing_attribute

SHEET="""|地点|场次|份数|票价|组别|
|---|---|---:|---:|---|
|南门|白场|69|4.10|西侧|
|南门|夜场|8|0.5|北侧|
|西门|白场|7|0.2|北侧|
|西门|夜场|61|4.20|北侧|
|东门|中场|20|-3|甲班|"""


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.rows=grid(SHEET)

    def test_cross_product(self):
        r=resolve("南门白场、西门夜场的份数合计多少？",self.rows)
        self.assertIn("合计130",r)
        self.assertEqual(r.count('[1]'),2)
        self.assertNotIn("份数为7",r)

    def test_shared_key(self):
        self.assertIn("相差61",resolve("南门白场与夜场份数相差多少",self.rows))
        self.assertIn("合计150",resolve("南门白场、西门夜场和东门中场的份数合计",self.rows))

    def test_decimal(self):
        self.assertIn("平均值为4.15",resolve("南门白场和西门夜场这两项的票价平均值是多少",self.rows))
        self.assertIn("合计150",resolve("南门白场、西门夜场和东门中场三项份数总计",self.rows))
        self.assertEqual(resolve("南门白场和西门夜场共三项份数合计",self.rows),INSUFFICIENT)
        self.assertEqual(resolve("南门白场的组别负责人电话是多少",self.rows),INSUFFICIENT)
        self.assertIn("相差0.1",resolve("南门白场、西门夜场的票价相差多少？",self.rows))
        self.assertIn("平均值为4.15",resolve("南门白场和西门夜场平均票价",self.rows))

    def test_missing_row_or_unknown_op(self):
        for q in ("南门白场和东门夜场的票价合计","南门白场和西门夜场与远郊晚场的票价合计",
                  "南门白场和西门夜场票价加权平均","南门白场和西门夜场票价与份数合计"):
            self.assertEqual(resolve(q,self.rows),INSUFFICIENT,q)

    def test_ambiguous(self):
        self.assertFalse(grid(SHEET.replace("组别","地点")))
        self.assertFalse(grid(SHEET.replace("甲班|","甲班|简|")))
        q="南门白场与西门夜场的份数合计"
        self.assertEqual(resolve(q,self.rows+self.rows[:1]),INSUFFICIENT)
        for bad in ("","-","1e3","3元","未知"):
            self.rows[0]["份数"]=bad
            self.assertEqual(resolve(q,self.rows),INSUFFICIENT)

    def test_repair(self):
        s=[dict(title="保管办法",text=SHEET)]
        g=Mock(return_value=dict(response=json.dumps(dict(依据="无",行号=[],结论="121"))))
        self.assertIn("合计130",extract("ds7b-fast","保管办法南门白场和西门夜场份数合计",s,1,g))
        self.assertEqual(g.call_count,1)

    def test_conflict_differs_from_silence(self):
        q="石库店与青团店都要求能打印和无线投屏，哪些满足？"
        pair=[dict(title=t,text="支持打印。") for t in ("石库店","青团店")]
        self.assertTrue(unproven(q,pair))
        pair[0]['text']="支持打印和无线投屏。"
        self.assertTrue(unproven(q,pair))
        pair[1]['text']="支持打印，不支持无线投屏。"
        self.assertFalse(unproven(q,pair))

    def test_missing(self):
        self.assertTrue(missing_attribute("移交单的厂商是哪家？","移交单请签字。"))
        self.assertFalse(missing_attribute("客服电话是多少？","客服 12345678"))

    def test_locate(self):
        q="查《文具柜》，缺损登记先找谁，接着填什么？"
        s=dict(title="文具柜",text="旧版缺损登记先找谁，仅供参考。\n缺损登记先找仓管，接着填写报修单。")
        self.assertIn('仓管',locate_section(q,[(2,s)]))
        self.assertIsNone(locate_section(q,[(1,s),(2,s)]))
        self.assertEqual(locate_section("缺损登记的热线电话是多少？",[(1,s)]),INSUFFICIENT)
