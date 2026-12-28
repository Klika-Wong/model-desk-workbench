"""Conservative execution over explicit source rows. No expression evaluation."""
from dataclasses import dataclass
from fractions import Fraction
import re
from knowledge_matrix import clean, pairs, _TITLE, _LIMIT
from knowledge_answers import INSUFFICIENT
from knowledge_verify import grid

_UNITS={}
for dimension,units in (
    ('time',{'秒':1,'分钟':60,'小时':3600}),
    ('length',{'毫米':1,'厘米':10,'米':1000,'公里':1000000,'千米':1000000}),
    ('mass',{'克':1,'千克':1000,'公斤':1000,'吨':1000000}),
    ('money',{'元':1,'万元':10000,'亿元':100000000}),
    ('people',{'人':1,'万人':10000,'亿人':100000000}),
    ('area',{'平方米':1,'平方公里':1000000,'平方千米':1000000}),
    ('volume',{'毫升':1,'升':1000,'立方米':1000000}),
    ('power',{'瓦':1,'千瓦':1000,'兆瓦':1000000})):
    for u,n in units.items():_UNITS[u]=(dimension,n)
for u in ('件','次','台','辆','个','条','册','张','份','座','套','页','项','天','年','艘','间','部'):
    _UNITS[u]=(u,1)
_UNIT='|'.join(sorted(_UNITS,key=len,reverse=True))
_NUM=r'(?<![\d.\-,])(?:\d{1,3}(?:,\d{3})+|\d{1,14})(?:\.\d{1,6})?'
_VALUE=re.compile('('+_NUM+')('+_UNIT+')(?!/|每|²|³|里|元|米|秒|次|民币)')
_REPEAT=re.compile(r'(?<![\d.])([1-9]\d{0,4}|[一二三四五六七八九两十])(?:个)?([一-龥]{1,4}?)(?:进行|组成|举办)?[,;、]?(?:每(?:个)?\2|各)(?:为|需|用时|长|计|有|包含|装|可装|耗时|持续|共|可容纳)*('+_NUM+')('+_UNIT+')(?!/|每)')
_OP=re.compile('总和|合计|加起来|一共|总计|相差|之差|差多少|差几|多多少|少多少|高多少|低多少|平均|几倍|多少倍|最[长短多高少大小低]|更[长短多高少大小低]')
_DIGIT=dict(zip('一二三四五六七八九两十',[1,2,3,4,5,6,7,8,9,2,10]))
def number(s):
    return Fraction(_DIGIT[s]) if s in _DIGIT else Fraction(s.replace(',',''))

def show(x):
    if x.denominator==1:return str(x.numerator)
    for n in range(1,10):
        v=x*10**n
        if v.denominator==1:
            whole,frac=divmod(abs(v.numerator),10**n)
            return ('-' if x<0 else '')+f'{whole}.{frac:0{n}d}'
    return str(x)

@dataclass(frozen=True)
class Fact:
    value:Fraction
    unit:str
    ref:int
    quote:str
    expression:str
    specificity:int=0

def convert(fact,unit):
    dim,factor=_UNITS[fact.unit]
    target,scale=_UNITS[unit]
    if dim!=target:raise ValueError('单位不兼容')
    return fact.value*factor/scale

def _bounded(s):
    return bool(_LIMIT.search(s) or re.search('近似|约为|多达|余|左右|逾|大于|小于|估计|将近|不含税|负|不少|不超|不满|不到|以[上下]|[±%]|[0-9]多',s))

def _facts(t,q,i,unit):
    # Normalize delimiters after NFKC, preserving thousands separators.
    s=re.sub(r'(?<!\d),|,(?!\d{3}(?:\D|$))',';',clean(t))
    for m in _REPEAT.finditer(s):
        if _bounded(s[max(0,m.start()-4):m.end()+2]):continue
        count,kind,value,u=m.groups()
        if _UNITS[u][0]!=_UNITS[unit][0]:continue
        if kind not in q and not pairs(s)&pairs(q) and not (_UNITS[u][0]=='time' and re.search('净|不计|不含|不算',q)):continue
        if _UNITS[u][0]=='time' and re.search('休息|间隔|暂停',s) and not re.search('净|不算|不计|去除|扣除|不含',q):continue
        n,x=number(count),number(value)
        yield Fact(n*x,u,i,t,f'{show(n)} × {show(x)}{u}')
    for m in _VALUE.finditer(s):
        val,u=m.groups()
        if _UNITS[u][0]!=_UNITS[unit][0]:continue
        left=re.split('[;:。、]',s[:m.start()])[-1][-24:]
        if _bounded(left+s[m.start():m.end()+2]) or re.search(r'[0-9]/$|每|各|[0-9][-至到]$',left):continue
        label=re.sub('(?:达到|约为|总计|共计|共有|为|是|有|共|约|计|达|长达)+$','',left)
        # Use the immediate field, not an arbitrary number elsewhere in this source.
        width=max((n for n in range(2,min(16,len(label))+1)if label[-n:] in q),default=0)
        if width<2:continue
        if re.search('净|打满|不算|不计',q):continue
        if re.search('预计|计划|曾经|原为|此前',left) and not re.search('预计|计划|曾经|原为|此前',q):continue
        yield Fact(number(val),u,i,t,val+u,width)

def _operations(q):
    ops=[]
    for k,pat in [('sum','总和|合计|加起来|一共|总计'),('diff','相差|之差|差多少|差几|多多少|少多少|高多少|低多少'),
                  ('mean','平均'),('ratio','几倍|多少倍'),('max','最[长多高大]|更[长多高大]'),('min','最[短少小低]|更[短少小低]')]:
        if re.search(pat,q):ops.append(k)
    return ops

def calculate(labels,values,ops,unit):
    total=sum(values)
    out=[]
    for op in ops:
        if op in ('min','max'):
            value=(max if op=='max' else min)(values)
            who='、'.join(n for n,v in zip(labels,values) if v==value)
            out.append(('最大值' if op=='max' else '最小值')+f'为{show(value)}{unit}（{who}）')
        elif op=='sum':out.append('合计'+show(total)+unit)
        elif op=='mean':out.append('平均值'+show(total/len(values))+unit)
        elif op=='diff' and len(values)==2:out.append('相差'+show(abs(values[0]-values[1]))+unit)
        elif op=='ratio' and len(values)==2 and values[1]:
            out.append(labels[0]+'是'+labels[1]+'的'+show(values[0]/values[1])+'倍')
        else:return ''
    return '，'.join(out)

def execute(question,sources,unique):
    """Return None for an unsupported plan. Only aggregate a complete matrix."""
    from knowledge_subqueries import _sentences
    labels=list(dict.fromkeys(_TITLE.findall(question)))
    q=clean(_TITLE.sub('',question))
    if not 1<=len(labels)<=4 or not _OP.search(q):return
    if any(grid(s['text'])for s in sources):return
    if re.search('至少|至多|不足|不超过|最多能|最少需|同比|环比|百分|增幅|下降|增长|分别比|假如|假设|若|折扣|按比例|每年|人均',q):return
    units=set(re.findall(r'(?:多少|几|以|换算成|统一为|按)('+_UNIT+')',q))
    if not units:units=set(re.findall(r'用('+_UNIT+')',q))
    if len(units)!=1:return
    unit=units.pop()
    ops=_operations(q)
    if re.search('(?:[？?].+)(?:哪年|谁|何时|在哪|为什么|如何|几月|为何|具体)',q):return
    if re.search('分[别开].+加|先.+再|然后.+减|之和再|之差再|增加到|减少到',q):return
    if len(labels)==1 and ops!=['sum']:return
    if re.search(r'\d+(?:\.\d+)?(?!\d|年)',q):return
    if re.search('几倍|多少倍',q) and not re.search('是.+的',question):return
    if 'ratio' in ops and not re.search('《[^》]+》[^《？?]*是《[^》]+》',question):return
    if any(x in ops for x in ('diff','ratio')) and len(labels)!=2:return
    if re.search('[？?；;].+',q) and not re.search('净|不计|不含|不算',q):return
    if len(re.findall(r'[？?]',q))>1 and not re.search('各|分别',q):return
    rows=[]
    for name in labels:
        choices={}
        for i,s in enumerate(sources,1):
            if name not in unique or s['title']!=name:continue
            for t in _sentences(s):
                for fact in _facts(t,q,i,unit):
                    if len(labels)==1 and '×' not in fact.expression:continue
                    if any(y not in t and y not in name for y in re.findall(r'\d{4}年',q)):continue
                    key=(convert(fact,unit),fact.expression)
                    if key not in choices or choices[key].specificity<fact.specificity:choices[key]=fact
        if choices and all(f.specificity for f in choices.values()):
            width=max(f.specificity for f in choices.values())
            if width>=3:choices={k:f for k,f in choices.items() if f.specificity==width}
        rows.append(next(iter(choices.values())) if len(choices)==1 else None)
    if not any(rows):return
    # Avoid combining unrelated fields with different shared suffixes.
    if len(labels)>1:
        direct=[r for r in rows if r and r.specificity]
        if direct:
            scopes=[]
            for r in direct:
                keys=set()
                for m in _VALUE.finditer(clean(r.quote)):
                    if m[0]==r.expression:
                        left=re.sub('(?:达到|总计|共计|共有|为|是|有|共|计|达|长达)+$','',clean(r.quote)[:m.start()])
                        if len(left)>=r.specificity:
                            keys.add(left[-r.specificity:])
                scopes.append(keys)
            if not all(scopes):return
            if len(set.union(*scopes))!=1:return
            field=next(iter(scopes[0]))
            # Do not accept a bare suffix when the original question specifies
            # a compound field and none of the source rows actually matches it.
            if len(field)==2 and re.search(r'[一-龥]{2}'+re.escape(field),q):
                prefix=q.split(field)[0].rstrip('的是为按及与和,')
                if prefix and q.split(field)[0][-1:] not in '的是为按及与和,' and len(prefix)>=2:return

    output=[]
    for name,r in zip(labels,rows):
        if not r:
            output.append(f'《{name}》'+INSUFFICIENT)
            continue
        v=show(convert(r,unit))+unit
        formula=r.expression+' = ' if r.expression!=v else ''
        output.append(f'《{name}》{formula}{v}。\n{r.quote} [{r.ref}]')
    if len(labels)>1:
        summary=calculate(labels,[convert(r,unit) for r in rows],ops,unit) if all(rows) else ''
        output.append((summary or '缺少唯一、可比较的数值，无法汇总')+'。')
    return '\n'.join(output)

def reserve(rows,ranked,q):
    """Reserve one slot per exact named source for an explicit joint calculation."""
    names=list(dict.fromkeys(_TITLE.findall(q)))
    if not 2<=len(names)<=4 or not _OP.search(_TITLE.sub('',q)):return
    if not re.search('多少|几|各|分别|以.+为单位',q):return
    selected=[]
    for name in names:
        ids=[i for i,r in enumerate(rows) if r['title']==name]
        if len({rows[i]['path']for i in ids})!=1:return
        if any(grid(rows[i]['text'])for i in ids):return
        selected.append(max(ids,key=lambda i:(len(pairs(q)&pairs(rows[i]['text'])), -i)))
    return list(dict.fromkeys(selected+list(ranked)))[:5]
