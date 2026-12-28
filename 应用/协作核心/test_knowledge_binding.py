import unittest
from knowledge_steps import execute
from knowledge_bindings import constrained,compact,match
from knowledge_answers import INSUFFICIENT

class FieldTest(unittest.TestCase):
    def test_compound(self):
        docs=[dict(path=k,title=k,text=t)for k,t in [
            ('甲','营业收入为1.5万元。投资收入为3万元。'),
            ('乙','营业收入为5000元。投资收入为1万元。')]]
        v=execute('《甲》《乙》的营业收入合计多少元？',docs,{'甲','乙'})
        self.assertIn('合计20000元',v)
        docs[1]['text']='投资收入为5000元，工资收入为12000元。'
        v=execute('《甲》《乙》的营业收入合计多少元？',docs,{'甲','乙'})
        self.assertFalse(v and '合计' in v)
        docs[1]['text']='投资收入为5000元。'
        self.assertFalse(execute('《甲》《乙》的营业收入合计多少元？',docs,{'甲','乙'}))

    def test_interval(self):
        self.assertTrue(constrained(compact('20至24岁有多少人'),compact('20—30岁共有100人')))
        self.assertFalse(constrained(compact('20至24岁有多少人'),compact('20—24岁共有100人')))

    def test_bound(self):
        docs=[dict(text='优品合格率为78%。设备开机率为90%。')]
        self.assertIn('78%',match('优品合格率是多少',[1],docs,INSUFFICIENT))
        self.assertEqual(match('优品合格率是多少',[],docs,INSUFFICIENT),INSUFFICIENT)
        self.assertEqual(match('共有多少人持有驾驶证',[1],docs,'全年员工共有60人。 [1]'),INSUFFICIENT)
