import unittest
from unittest.mock import Mock
from knowledge_obligations import missing, conclusion, cover
from knowledge_scope import bind, answer_named
from knowledge_answers import INSUFFICIENT


class IndependentEvidence(unittest.TestCase):
    def test_supported_topic_is_not_a_supported_field(self):
        self.assertTrue(missing('设备的承载力是多少千克？',['设备自重500千克。']))
        self.assertFalse(missing('设备的承载力是多少千克？',['承载力为500千克。']))

    def test_compound_field(self):
        self.assertTrue(missing('其中备用容量具体多少GB？',['容量12GB。']))
        self.assertFalse(missing('其中备用容量具体多少GB？',['备用容量12GB。']))

    def test_ambiguous_or_mixed_units(self):
        for value in ['容量3MB','容量3-4GB','容量约3GB','容量3GB，容量5GB','容量-3GB']:
            self.assertFalse(conclusion('容量相差多少？',[('甲','容量7GB'),('乙',value)]))

    def test_arithmetic(self):
        rows=[('甲','容量7.1GB'),('乙','容量4.2GB')]
        self.assertEqual(conclusion('容量相差多少？',rows),'相差 2.9GB。')
        self.assertEqual(conclusion('容量合计多少？',rows),'合计 11.3GB。')
        self.assertEqual(conclusion('蓝线和红线是否相同？',[('甲','蓝线(24m)\n红线(24m)')]),'两者相同。')

    def test_preserve_both_quantities(self):
        texts=['蓝线的说明']*6+['红线 4m','蓝线 6m']
        opts=[(1,1,i,t)for i,t in enumerate(texts)]
        self.assertEqual(cover('红线和蓝线各多少米？',opts,[0,1,2,3,4])[:2],[6,7])

    def test_single_section(self):
        rows=[dict(title=k,heading=k,text='# '+k+'\n'+k+'内部编号用于存放测试样品。'+
                   '请仔细按说明操作并按顺序执行，完成后按检查单核对全部控制项。'+t,n=0,path=k)
              for k,t in [('分析设备','设备的承载力是75千克。'),('测量设备','设备自重60千克。')]]
        q='分析设备、测量设备的承载力分别是多少千克？'
        self.assertIsNone(bind(rows,[1,0],q))
        self.assertEqual(bind(rows,[1,0],'分析设备的承载力是多少千克？')[0],[0])
        for r in rows:
            r['heading']='属性'
        rows += [dict(r,n=1,heading='附注',text='需要先调试设备才能开机。') for r in rows]
        chosen,names=bind(rows,[1,0],q)
        self.assertEqual(chosen[:2],[0,1])
        gen=Mock(return_value={'response':'{"证据":[1]}'})
        self.assertEqual(answer_named('ds7b-fast',q,names,rows,gen),INSUFFICIENT)


class ArithmeticGrounding(unittest.TestCase):
    def test_cross_document_operands(self):
        from knowledge_grounding import check_support
        q='仓库甲与仓库乙容量合计多少？'
        a='仓库甲容量1.25GB，仓库乙容量2GB，合计3.25GB。[1][2]'
        src=[dict(title='仓库甲',text='容量1.25GB，最大容量2GB。'),dict(title='仓库乙',text='容量2GB。')]
        self.assertEqual(check_support(q,a,src),a)
        for wrong in [a.replace('3.25','4.25'),a.replace('2GB','2MB'),a.replace('2GB','12GB'),a.replace('2GB','1-2GB')]:
            self.assertEqual(check_support(q,wrong,src),INSUFFICIENT)
        src[1]['text']='由管理员配置。'
        self.assertEqual(check_support(q,a,src),INSUFFICIENT)

    def test_difference(self):
        from knowledge_grounding import supported_arithmetic
        a='甲长度7.9米，乙长度4.7米，相差3.2米。[2][1]'
        src=[dict(title='乙',text='长度4.7米'),dict(title='甲',text='长度7.9米')]
        self.assertTrue(supported_arithmetic('长度相差多少',a,src))
        self.assertFalse(supported_arithmetic('长度相差多少',a.replace('3.2米','3.1米'),src))
        self.assertFalse(supported_arithmetic('长度合计多少',a,src))
