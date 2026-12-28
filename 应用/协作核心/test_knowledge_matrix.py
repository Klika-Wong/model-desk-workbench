import unittest
from unittest.mock import Mock
from knowledge_answers import INSUFFICIENT
from knowledge_subqueries import plan_questions, answer_parts
from knowledge_matrix import consistent, matrix, combine, clock_answer, compute, Cell


class EvidenceMatrixTests(unittest.TestCase):
    def setUp(self):
        self.sources=[dict(path=n,title=n,text=t,n=0) for n,t in [
            ('甲册','上月收件为12件。退款为30元。'),
            ('乙册','上月收件为15件。明日不得进入仓库。')]]
        self.jobs=[(s['title'],'上月收件多少件',s['title'],[i])for i,s in enumerate(self.sources,1)]

    def test_crossed_citations(self):
        rows=matrix(self.jobs,self.sources,['上月收件为15件。 [2]','上月收件为15件。 [2]'])
        self.assertIn('scope',rows[0].missing)
        self.assertFalse(rows[1].missing)
        self.assertFalse(compute('合计多少件',rows))

    def test_partial(self):
        s=combine('合计多少件',self.jobs,self.sources,['上月收件为12件。 [1]','上月收件为19件。 [2]'])
        self.assertIn('12件',s)
        self.assertIn(INSUFFICIENT,s)
        self.assertNotIn('31件',s)

    def test_shared_field(self):
        q='《甲册》和《乙册》的上月收件合计多少件？'
        order,jobs=plan_questions(self.sources,[1,0],q)
        result=answer_parts('ds7b-fast',jobs,[self.sources[i] for i in order],Mock(return_value=dict(response='{"1":1,"2":1}')),q)
        self.assertIn('合计27件',result)
        self.assertIn('[1]',result)
        self.assertIn('[2]',result)

    def test_time(self):
        a=Cell('','',(),((1,'班车7时48分发车，8时13分到达。'),),())
        self.assertIn('25分钟',compute('过了多少分钟',[a]))
        for t in ['3月10日7时48分，3月11日8时13分','约7时48分，8时13分','7时48分次日8时13分','7时48分，8时13分和8时24分']:
            self.assertFalse(compute('相隔多少分钟',[Cell('','',(),((1,t),),())]))

    def test_temperature(self):
        c=Cell('','',(),((1,'上层22℃，下层17℃。'),),())
        self.assertIn('5℃',compute('上层比下层高多少摄氏度',[c]))
        self.assertFalse(compute('上下班相差多少分钟',[c]))

    def test_no_unrelated_units(self):
        for value in ['总计3元','大约3件','从3件增加到5件','3至6件']:
            rows=[Cell('','',(),((1,'甲组5件'),),()),Cell('','',(),((2,value),),())]
            self.assertFalse(compute('合计多少件',rows))

    def test_numeric_support_and_negation(self):
        for a in ('上月收件为15件。[1]','明日进入仓库。[2]','上月收件为15件。[3]','上月收件多少件？[1]'):
            self.assertFalse(consistent('上月收件多少件？',a,self.sources),a)
        self.assertTrue(consistent('上月收件多少件？','上月收件为12件。[1]',self.sources))

    def test_required_sources(self):
        self.assertFalse(consistent('《甲册》和《乙册》各有几件？','上月收件为12件。[1]',self.sources))
        self.assertTrue(consistent('《甲册》和《乙册》各有几件？','上月收件为12件。[1]\n上月收件为15件。[2]',self.sources))
