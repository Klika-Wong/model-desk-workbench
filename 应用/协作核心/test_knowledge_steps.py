import unittest
from fractions import Fraction
from knowledge_steps import execute,calculate,show,Fact,convert
from knowledge_coverage import verify_titles,complete
from knowledge_answers import INSUFFICIENT

class Steps(unittest.TestCase):
    def run_case(self,q,*texts):
        docs=[dict(path=k,title=k,text=t,n=0)for k,t in zip('甲乙丙丁',texts)]
        return execute(q,docs,set('甲乙丙丁'))

    def test_composition(self):
        r=self.run_case('《甲》《乙》《丙》净时长各几分钟，哪个最长？','分为3节，每节2分钟。','分两个阶段进行，各90秒。','分4个时段，每个时段3分钟。')
        self.assertIn('最大值为12分钟（丙）',r)
        self.assertIn('3分钟',r)
        self.assertIn('[2]',r)

    def test_unit(self):
        self.assertEqual(convert(Fact(2,'吨',1,'',''),'克'),2000000)
        with self.assertRaises(ValueError):convert(Fact(2,'秒',1,'',''),'克')
        self.assertEqual(show(Fraction(7,8)),'0.875')
        self.assertEqual(show(Fraction(1,3)),'1/3')

    def test_missing(self):
        s=self.run_case('《甲》《乙》里程合计多少米？','里程为1公里。','售价8元。')
        self.assertIn('1000米',s)
        self.assertIn('无法汇总',s)
        self.assertNotIn('合计1000米',s)
        self.assertIn(INSUFFICIENT,s)

    def test_mixed(self):
        s=self.run_case('《甲》《乙》里程平均多少米？','里程为1公里。','里程为250米。')
        self.assertIn('平均值625米',s)
        s=self.run_case('《甲》《乙》里程相差多少米？','里程为1公里。里程为2公里。','里程为250米。')
        self.assertIn('无法汇总',s)

    def test_bounds(self):
        for s in ['里程约为1公里。','里程为10至12公里。','里程为3公里/小时。']:
            answer=self.run_case('《甲》《乙》里程相差多少米？',s,'里程为250米。')
            self.assertIn('无法汇总',answer)

    def test_joint(self):
        q='《甲》《乙》里程合计多少米？'
        self.assertFalse(execute(q,[dict(title='甲',path='a',text='里程为30米。')],set()))
        self.assertFalse(calculate(['a','b'],[1,0],['ratio'],'人'))
        self.assertEqual(verify_titles(q,[dict(title='甲',path='a',text='里程为30米。')],'里程为30米。[1]'),INSUFFICIENT)

    def test_named_set(self):
        doc=dict(title='甲',path='a',text='培训课程分为入门、实操和考核三段。')
        r=complete('培训课程有哪三段',[1],[doc],INSUFFICIENT)
        self.assertIn('实操',r)
        self.assertEqual(complete('培训课程有哪三段',[],[doc],INSUFFICIENT),INSUFFICIENT)
