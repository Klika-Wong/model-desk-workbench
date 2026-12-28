import unittest
from unittest.mock import Mock
from knowledge_verify import decide_pair, unproven
from knowledge_context import extract
from knowledge_passages import read_passages
from knowledge_answers import INSUFFICIENT


class EvidenceRegression(unittest.TestCase):
    def setUp(self):
        self.q="东柳馆与西桥馆要投影和音响，哪一家可选？"
        self.items=[dict(path=t,title=t,text=x,heading=t) for t,x in
                    [('东柳馆','有投影，没有音响。'),('西桥馆','有音响和投影。')]]

    def test_question(self):
        self.assertFalse(unproven(self.q,self.items))
        self.assertIn('只有《西桥馆》',decide_pair(self.q,self.items))

    def test_both(self):
        self.items[0]['text']='提供投影和音响。'
        self.assertIn('两项都符合',decide_pair(self.q,self.items))
        self.assertIn('两项都符合',decide_pair('东柳馆和西桥馆，有投影且提供音响的有哪些？',self.items))

    def test_missing(self):
        for s in self.items:s['text']='可以借书。'
        self.assertEqual(decide_pair('借书之外需要自动还书机，东柳馆和西桥馆哪个能用？',self.items),INSUFFICIENT)

    def test_unrelated(self):
        self.assertIsNone(decide_pair('东柳馆与西桥馆哪个提到了投影？',self.items))

    def test_truncation(self):
        fact='鲜花暂存先剪根，放在遮阴棚，移交前贴标签。'
        doc=dict(path='a',title='花木仓库',heading='日常操作',text='日常操作。\n'*32+fact)
        gen=Mock(return_value={'done_reason':'length','response':'虚构结论'})
        ans=extract('ds7b-fast','花木仓库鲜花暂存先做什么，放在哪，移交前怎么做？',[doc],1,gen)
        self.assertIn(fact,ans)
        self.assertNotIn('虚构',ans)
        self.assertEqual(extract('ds7b-fast','花木仓库出库条件是什么？',[doc],1,gen),INSUFFICIENT)

    def test_section_ids(self):
        doc=dict(path='s',title='车辆手册',heading='取车',text='取车之前由门卫逐个核验证件。')
        gen=Mock(return_value={'response':'{"证据":[1]}'})
        ans=read_passages('ds7b-fast','取车之前谁核验证件？',[doc],1,gen)
        self.assertIn('门卫',ans)
        gen.return_value={'response':'{"证据":[true]}'}
        with self.assertRaises(ValueError):
            read_passages('ds7b-fast','取车之前谁核验证件？',[doc],1,gen)


class FieldRegression(unittest.TestCase):
    def test_mismatched_fields(self):
        from knowledge_fields import unsupported
        bad = [
            ("附件总容量上限是多少 GB？", "单个文件上限为 20 GB。"),
            ("翻页标记过了多少分钟会失效？", "标记用于查询后面 20 条结果。"),
            ("操作耗时多少秒？", "操作耗时未测，共执行 8 次。"),
            ("最低显存要求是多少 GB？", "机器有 32 GB 内存。"),
            ("客户端用什么快捷键切换界面？", "点选设置可以切换界面。"),
            ("接待了多少名游客？", "展览在 2025 年举行。"),
            ("v2 和 v6 的界面端口是否一致？", "v6 支持动态端口。"),
            ("在哪提交？申请费用是多少元？", "在前台提交。"),
        ]
        for query, text in bad:
            with self.subTest(query=query):
                self.assertTrue(unsupported(query, [text]))

    def test_supported(self):
        from knowledge_fields import unsupported
        self.assertFalse(unsupported("总容量是多少 GB？", ["总容量为 40 GB。"]))
        self.assertFalse(unsupported("标记过了多少分钟会失效？", ["标记有效期为 30 分钟。"]))
        self.assertFalse(unsupported("v2 与 V6 的端口？", ["固定为 8080", "随机"], ["v2", "V6"]))

    def test_unrelated_date(self):
        from knowledge_fields import unsupported_date
        rows = [dict(text="发布说明"), dict(text="参考协议 2024-04-10")]
        q = "首个版本哪天发布？"
        self.assertTrue(unsupported_date(q, "2024-04-10[1]", rows))
        self.assertTrue(unsupported_date(q, "2024-04-10[2]", rows))
        rows[0]["text"]="2024-04-10 发布首个版本。"
        self.assertFalse(unsupported_date(q, "2024-04-10[1]", rows))

    def test_fact_specificity(self):
        from knowledge_fields import unsupported
        self.assertTrue(unsupported("新增司机的姓名是什么？", ["新服务区有三个停车场。"]))
        self.assertTrue(unsupported("仓库每年节省百分之多少？", ["仓库开放了三个取货口。"]))
        self.assertFalse(unsupported("每年节省百分之多少？", ["每年节省约 15%。"]))
        self.assertFalse(unsupported("好几个服务能一起启动吗？", ["可以同时启动多个服务。"]))
        self.assertFalse(unsupported("记录放在哪个目录？", ["记录放在 ./logs 下面。"]))

class NamedSections(unittest.TestCase):
    def setUp(self):
        self.rows=[dict(title=name+"的用法",heading=heading,text=t,n=i,path=name) for name,line in
                   [("低温箱","开机校准时间 15 分钟。"),("高温箱","开机校准时间 5 分钟。")]
                   for i,(heading,t) in enumerate([("特征","支持每天开机。"),("校准",line)])]
        self.ask="低温箱和高温箱的开机校准时间分别是多少分钟？"

    def test_disjoint_subjects(self):
        from knowledge_scope import bind,answer_named
        ids,names=bind(self.rows,[0,1,2,3],self.ask)
        gen=Mock(return_value={'response':'{"证据":[1]}'})
        a=answer_named('ds7b-fast',self.ask,names,[self.rows[i] for i in ids],gen)
        self.assertEqual(gen.call_count,2)
        self.assertIn('15 分钟。 [1]',a)
        self.assertIn('5 分钟。 [2]',a)

    def test_cannot_borrow_time(self):
        from knowledge_scope import bind,answer_named
        self.rows[-1]['text']='开机校准必须手动进行。'
        ids,names=bind(self.rows,[0,1,2,3],self.ask)
        gen=Mock(return_value={'response':'{"证据":[1]}'})
        self.assertEqual(answer_named('ds7b-fast',self.ask,names,[self.rows[i] for i in ids],gen),INSUFFICIENT)

    def test_free_text_and_missing_fields(self):
        from knowledge_fields import unsupported_citation
        self.assertTrue(unsupported_citation("维护的截止日期是什么？","2026年1月[1]",self.rows))
        self.assertTrue(unsupported_citation("产品实测耗时是多少？","5 分钟[1]",self.rows))

    def test_distinct_dimensions(self):
        from knowledge_fields import missing_value
        self.assertTrue(missing_value('钢板厚度是多少毫米？','宽度为50毫米。'))
        self.assertFalse(missing_value('钢板厚度是多少毫米？','板厚约3毫米。'))
        self.assertTrue(missing_value('耗电多少度电？','额定功率850W。'))
        self.assertFalse(missing_value('耗电多少度电？','本次耗电0.6度电。'))
        self.assertTrue(missing_value('净含量是多少克？','瓶重20克。'))
