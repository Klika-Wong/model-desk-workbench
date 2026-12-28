import unittest
from knowledge_alignment import finish, shared_location, align, relative_difference
from knowledge_answers import INSUFFICIENT
from knowledge_matrix import consistent


class EvidenceAlignmentTests(unittest.TestCase):
    def setUp(self):
        self.docs=[dict(path=k,title=k,text=t,n=0) for k,t in [
            ('甲册','冬季展演在市民服务中心举行。'),
            ('乙册','夏季大会在市民服务中心召开。')]]

    def test_two_witnesses(self):
        q='《甲册》和《乙册》场馆是不是同一个？'
        s=finish(q,self.docs,INSUFFICIENT)
        self.assertIn('市民服务中心',s)
        self.assertIn('[1]',s)
        self.assertIn('[2]',s)
        self.docs[1]['text']='夏季大会在新区会展中心召开。'
        self.assertEqual(finish(q,self.docs,'在市民服务中心举行。[1]'),INSUFFICIENT)

    def test_missing_title(self):
        self.assertFalse(consistent('《甲册》《丙册》提到哪个地点？','冬季展演在市民服务中心举行。[1]',self.docs))
        self.assertFalse(shared_location('《甲册》和《丙册》是不是同一地点？',self.docs))

    def test_difference(self):
        self.docs[0]['text']='本月收入按渠道分为：零售19.2元、直销14元、批发10元。'
        q='《甲册》零售比批发多多少元？'
        self.assertIn('9.2元',finish(q,self.docs,'差10元。[1]'))
        self.docs[0]['text']='零售19元、批发10件。'
        self.assertFalse(relative_difference(q,self.docs))
        self.docs[0]['text']='零售19元、批发10元、批发12元。'
        self.assertFalse(relative_difference(q,self.docs))
        self.docs[0]['text']='零售约19元、批发10元。'
        self.assertFalse(relative_difference(q,self.docs))

    def test_identifier(self):
        self.assertEqual(align('排到7号的是哪位顾客',[1],self.docs,'接待顾客到场。 [1]'),INSUFFICIENT)

    def test_recheck_scope(self):
        self.docs[0]['text']='维修站设在港口新区。'
        self.docs[1]['text']='维修站的联系号码已更新。'
        self.assertNotIn('港口',align('维修站在哪里',[2],self.docs,INSUFFICIENT))
        self.assertEqual(align('维修站在哪里',[],self.docs,INSUFFICIENT),INSUFFICIENT)


    def test_unit_alias(self):
        quote='旋钮能转过180°。 [1]'
        self.assertEqual(align('旋钮能转过多少度',[1],self.docs,quote),quote)

    def test_locative_needs_entity(self):
        self.docs[0]['text']='车间正在开展装配测试，安装进展顺利。'
        self.assertEqual(align('车间建在哪所学校',[1],self.docs,INSUFFICIENT),INSUFFICIENT)
