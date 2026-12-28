import json
import unittest
from unittest.mock import Mock
from knowledge_subqueries import _split, plan_questions, answer_parts
from knowledge_answers import INSUFFICIENT


class IndependentClauses(unittest.TestCase):
    def setUp(self):
        self.rows=[dict(title=t,path=t,n=0,heading=t,text='# '+t+'\n\n'+s) for t,s in (
            ('北仓','北仓本周到货登记总计45件。仓库在3层。'),
            ('南仓','南仓本周到货登记总计12件。货品的保管期限为8个月。'),
            ('西仓','西仓本周到货登记总计20件。'))]

    def ask(self,q,ids):
        selected,jobs=plan_questions(self.rows,[1,2,0],q)
        m=Mock(return_value={'response':json.dumps(ids)})
        answer=answer_parts('ds7b-fast',jobs,[self.rows[i] for i in selected],m)
        self.assertEqual(m.call_count,1)
        return answer

    def test_partial(self):
        q='《北仓》本周到货登记有多少件？保管期限为几个月？'
        a=self.ask(q,{'1':1,'2':1})
        self.assertIn('45件。 [1]',a)
        self.assertIn(INSUFFICIENT,a.split('第2问')[1])
        self.assertNotIn('8个月',a)

    def test_order_and_refs(self):
        a=self.ask('《北仓》到货登记有多少件；《西仓》到货登记是多少件？《南仓》保管期限为几个月？',{'1':1,'2':1,'3':1})
        for t in ['45件。 [1]','20件。 [2]','8个月。 [3]']:self.assertIn(t,a)
        self.assertNotIn(INSUFFICIENT,a)

    def test_unknown_document(self):
        a=self.ask('《未知库》保管期限几个月？《南仓》保管期限为几个月？',{'2':1})
        self.assertIn(INSUFFICIENT,a.split('第2问')[0])
        self.assertIn('8个月。 [1]',a)

    def test_no_joint_split(self):
        self.assertIsNone(plan_questions(self.rows,[0,1],'《北仓》和《南仓》合计多少件？'))
        self.assertEqual(len(_split('《检索，入门？》有哪些内容？谁负责？')),2)
        self.assertIsNone(plan_questions(self.rows,[0],'《北仓》列出哪些项目？'*5))

    def test_outside_scope(self):
        for value in (True,999,-1):
            with self.assertRaises(ValueError):
                self.ask('《南仓》保管期限为几个月？',{'1':value})


class ExactRelations(unittest.TestCase):
    def test_forward_and_reverse(self):
        from knowledge_pair_math import compute_relation
        self.assertEqual(compute_relation('货车和客车，后者是前者的几倍？',['本站的货车为2台，客车6台。']),'客车是货车的3倍。')
        self.assertEqual(compute_relation('甲区比乙区多几吨？',['甲区12.5吨，乙区10吨。']),'甲区比乙区多2.5吨。')
        self.assertEqual(compute_relation('一期比二期少多少人？',['一期21人，二期25人。']),'一期比二期少4人。')

    def test_do_not_invent_missing_or_ambiguous_operands(self):
        from knowledge_pair_math import compute_relation
        for data in ['甲组2件','甲组2件，乙组2箱','甲组2件，乙组0件','甲组2件，乙组约2件','甲组3件，乙组2件','甲组4件，乙组2件，乙组1件','甲组-4件，乙组2件']:
            self.assertFalse(compute_relation('甲组是乙组的几倍？',[data]),data)
