import unittest
from unittest.mock import Mock
from knowledge_answers import INSUFFICIENT
from knowledge_subqueries import answer_parts, plan_questions, _rescan
from knowledge_witness import Need


class LocalProof(unittest.TestCase):
    def test_owner_and_unit(self):
        request=Need.parse('甲班的收件量是多少件')
        self.assertTrue(request.support('甲班的收件量为35件。'))
        self.assertFalse(request.support('乙班的收件量为35件。'))
        self.assertFalse(request.support('甲班的收件量为35箱。'))
        self.assertFalse(request.support('甲班的收件量还没确定，但库存有35件。'))

    def test_dates(self):
        request=Need.parse('入库是几月几号')
        self.assertFalse(request.support('入库总计4件。'))
        self.assertTrue(request.support('3月12日入库。'))

    def test_year_binding(self):
        request=Need.parse('2022年成交多少件')
        self.assertFalse(request.support('2023年成交2件。'))
        self.assertTrue(request.support('2022年成交2件。'))

    def test_no_cross_sentence_join(self):
        rows=[dict(text='甲班的收件量没有统计。乙班的收件量为22件。')]
        self.assertFalse(_rescan(Need.parse('甲班的收件量是多少件'),[1],rows))

    def test_search_beyond_ten(self):
        source='本月维修多少件尚未结算。'*12+'本月维修一共22件。'
        call=Mock(return_value=dict(response='{"1":0}'))
        answer=answer_parts('ds7b-fast',[('本月维修有多少件','本月维修有多少件','月报',[1])],[dict(text=source)],call)
        self.assertIn('22件。 [1]',answer)
        self.assertEqual(call.call_count,1)
        self.assertNotIn('22件',call.call_args.args[1]['prompt'])

    def test_shared_predicate(self):
        docs=[dict(path=t,title=t,text=s) for t,s in [('蓝册','上周维修22件。'),('绿册','上周维修定价22元。')]]
        selected, jobs=plan_questions(docs,[1,0],'《蓝册》和《绿册》上周分别维修多少件？')
        self.assertEqual(len(jobs),2)
        call=Mock(return_value=dict(response='{"1":1,"2":1}'))
        answer=answer_parts('ds7b-fast',jobs,[docs[i]for i in selected],call)
        self.assertIn('22件。 [1]',answer)
        self.assertIn(INSUFFICIENT,answer.split('第2问')[1])
        self.assertIsNone(plan_questions(docs,[1,0],'《蓝册》和《绿册》合计多少件？'))


    def test_elapsed_and_clock(self):
        need=Need.parse('历时多久')
        self.assertFalse(need.support('2024年7月8日12时16分开始。'))
        self.assertTrue(need.support('2024年7月8日，历时约三小时。'))
        self.assertFalse(_rescan(need,[1],[dict(text='早班持续2小时。晚班持续3小时。')]))

    def test_unsupported_claim(self):
        from knowledge_witness import unverified_reading
        docs=[dict(text='合同完成率为92%，上月完成18条。'),dict(text='合同完成率为97%。')]
        self.assertTrue(unverified_reading('合同完成率是多少','97% [1]',docs))
        self.assertFalse(unverified_reading('合同完成率是多少','92% [1]',docs))
        self.assertTrue(unverified_reading('实施多少条','实施了9小时 [1]',[dict(text='工期9小时。')]))

    def test_short_lines(self):
        owner=Need.parse('2020年的优秀成员是谁')
        docs=[dict(text='2020年\n优秀成员\n李某')]
        proof=_rescan(owner,[1],docs)
        self.assertIn('李某',[x[3]for x in proof])
        self.assertFalse(_rescan(owner,[1],[dict(text='2020年。\n优秀成员\n李某')]))
