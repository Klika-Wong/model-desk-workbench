"""Local checks for a field, its value and its scope in a single source."""
import re
import unicodedata
from dataclasses import dataclass
from knowledge_obligations import _segments

_NUM = r'(?:\d+(?:\.\d+)?|[十百千万两零一二三四五六七八九半]+|数(?=年|日|周|天|小时|分钟|秒|月))'
_UNITS = r'分钟|小时|公里|千米|厘米|毫米|毫升|公斤|千克|毫秒|个月|万元|千瓦|幅|本|封|张|所|班|辆|支|卷|架|只|箱|袋|批|块|套|艘|秒|天|米|元|年|度|次|条|台|座|名|人|位|张|项|页|层|套|份|件|组|家|种|%|[a-zA-Z]{1,6}\b'
_WORD = re.compile(r'[a-z0-9]+|[\u3400-\u9fff]')
_REQUEST = re.compile('(?:哪[个种一位家台]?|什么|多少|几|谁|怎样|怎么|何时|为何|有没有|是否|能否|多长|多久|多高|多重)')
_COMMON = re.compile('分别|指出|文章|提到|列举|资料|据说|描述|各自|主要|文中|一下|给出|介绍|记录|请问|具体|大约|对应|根据|记载|提供|列出|说明|请把|看到|作者说')
_STOP = set('你那它么谁也或有是的在可把为于得对按用与到从和什么哪些多少几中上下吗了为何呢其还时这说请又能看着之来跟及而里各')
def norm(t):
    return unicodedata.normalize('NFKC', t).lower()

def _words(q):
    return set(_WORD.findall(_REQUEST.sub('',_COMMON.sub('',q))))-_STOP

def _pairs(q):
    return {s[i:i+2] for s in _segments(q) for i in range(len(s)-1)}

def _shape(q):
    """Required answer format, independent of subject and document."""
    if re.search('几种.+(哪些|什么)|几[个名位].+(谁|哪几个)',q):return ''
    unit=re.search(r'(?:几|多少)\s*('+_UNITS+r')',q)
    if unit:
        if unit[1]=='度':return _NUM+r'\s*(?:度|°)'
        return _NUM+r'\s*'+re.escape(unit[1])
    if re.search(r'几月几[日号]|哪一天|哪天|具体日期|确切日期',q):
        return r'\d+月\d+[日号]|\d{4}[./-]\d+[./-]\d+'
    if re.search(r'哪一年|哪年|何年',q):return _NUM+'年'
    if re.search(r'几点|几时',q):return r'\d+[:时点]'
    if re.search(r'百分之几|百分比|占比|比例',q):return r'\d+%|百分之|成[半之左右，。]|[0-9]:[0-9]'
    if re.search(r'多久|多长时间',q):return _NUM+r'\s*(?:年|个月|天|日|周|小时|分钟|秒)'
    if re.search('多重|重量是多少',q):return _NUM+r'\s*(?:[千毫公]?克|公斤|千斤|斤|吨|kg|mg|g\b)'
    if re.search(r'多少|多[高厚宽深]',q):return _NUM
    return ''

@dataclass(frozen=True)
class Need:
    terms: frozenset
    pairs: frozenset
    field: str
    value: str
    qualifiers: tuple
    strict: bool

    duration_only: bool = False

    @property
    def constrained(self):
        return bool(self.strict or self.value or self.qualifiers)

    @classmethod
    def parse(cls,goal):
        q=norm(goal)
        q=re.sub(r'^(?:想弄清楚?|想知道|帮我查查|我想了解|写到|提到|请问|请查一下)\s*','',q)
        q=re.sub(r'^(?:里|中)?的?[一二三四两2-4][次项件种篇个](?=.+(?:分别|多久|多长时间))','',q)
        terms=frozenset(_words(q))
        focus=re.split('[，,]',q)[-1]
        before=re.split('(?:为|是|有|共|达|约|在|各|一共)*(?:多少|几[个月名人次项条天年件份]|是哪|是谁|叫什么|是什么|为几)',focus)[0]
        after=re.search('(?:哪种|哪台|哪件|哪座|哪家|哪位|什么)([一-龥]{2,})',focus)
        field=''
        if after:
            field=re.split('用|执行|进行|负责|来|去|是|把|将|在|的|和|与|做|对|为',after[1])[0][:2]
        elif before!=focus or re.search('有没有|是否|有无|提供|给出',focus):
            parts=_segments(_COMMON.sub('',before.rstrip('了呢吗啊的是为共有各约')))
            if parts:field=parts[-1][-2:]
        qualifiers=tuple(re.findall(r'\d{4}年|(?<![a-z])v\d+(?:\.\d+)+',q))
        quoted=re.findall(r'[“「]([^”」]{2,})[”」]',q)
        strict=bool(re.search(r'有没有|是否|哪[种座台家]|谁|叫什么名字|有无|(?:有|写|提|记|说|含).+吗$|具体.{2,}吗$|精确|准确数',q))
        if strict and not field and q.endswith('吗'):field=q[:-1][-2:]
        if not strict and not _shape(q):field=''
        if re.search('几倍|多少倍|相差|比.+多|比.+少',q):field=''
        if re.search('几|多少',q) and len(terms)>3 and field and not strict:
            # General relational nouns can be implied by a numeric operator or unit.
            if re.search('值|限|范围|数量|总数|界|门槛|起点|统计|多少.+[一-龥]{4}',q):field=''
        if re.search('上限|下限|最高|最低',q):
            field=re.search('上限|下限|最高|最低',q)[0]
        owner=re.search(r'(?:^|[，,])([a-z0-9一-龥]{2,6})的[^的，,]+(?:多少|几[台件行项人条])',q)
        if owner and not re.match('按|对|关于|从|把|在|由|看|将|给|请',owner[1]) and _COMMON.sub('',owner[1])==owner[1] and not re.search('这个|那个|对应|各自|两者|它们',owner[1]):
            qualifiers+= (owner[1],)
        value=_shape(q)
        # Prefer the noun phrase closest to the question, never an arbitrary
        # earlier overlap in a long subject. Distinguish a named field from
        # a requested class (the answer can be an instance of that class).
        phrase=re.search(r'(?:的|所|什么)([一-龥]{2,8}?)(?:是(?:什么|多少)|吗|的[一-龥]{2,6})$',focus)
        detail=re.search('什么([一-龥]{2,5})的[一-龥]+$',focus)
        if detail:
            field,strict=detail[1][-2:],True
        elif phrase and (focus.endswith('吗') or (focus.endswith('是什么') and not re.search('解释|原因|为什么|意义|关系|用途|作用',focus))):
            field=phrase[1][-2:]
            strict=True
        if re.search(r'哪[所座台家间辆架套本张只部][一-龥]{2,}',focus):
            category=re.search(r'哪.[一-龥]{2}',focus)[0][-2:]
            field,strict=category,True
        if value==_NUM and field and field not in ('多少','几个'):
            strict=True
        if re.search('哪种|哪类',focus) and len(terms)>=7 and not value:
            strict=False
        if re.search('叫什么名字|姓名|是谁',focus) and field in ('名字','姓名'):
            field=''
        if value and value!=_NUM and not strict and (qualifiers or not any(field in s for s in _segments(q) if len(s)<=3)):
            field=''
        duration_only=bool(re.fullmatch(r'(?:该|本)?(?:操作|活动|工作|过程|任务|比赛|项目|行程|会议)?(?:持续|历时|用时|花了|需|耗时|花费|用了)?(?:多久|多长时间)',focus))
        return cls(terms,frozenset(_pairs(q)),field,value,qualifiers+tuple(quoted),strict,duration_only)

    def support(self,text):
        """Reject a reading whose label lives only in a different sentence."""
        t=norm(text)
        if self.duration_only:
            # Remove timestamps so clock minutes and calendar years cannot
            # create a false duration or hide the only genuine reading.
            t=_without_timestamp(t)
        if self.qualifiers and any(k not in t for k in self.qualifiers):return 0
        if self.value:
            readings=list(re.finditer(self.value,t))
            if not readings:return 0
            if self.qualifiers and not any(all(k in t[max(0,m.start()-48):m.end()+45] for k in self.qualifiers) for m in readings):
                return 0
            if self.field and self.field in t:
                if not any(self.field in t[max(0,m.start()-42):m.end()+35] for m in readings):return 0
        chars=self.terms & set(_WORD.findall(t))
        matches={k for k in self.pairs if k in t}
        density=len(chars)/max(1,len(self.terms))
        if self.value and self.qualifiers and not any(
            all(k in c for k in self.qualifiers) and re.search(self.value,c)
            for c in re.split(r'[；;。！？]|[，,](?:而|但|另|至于)',t)):
            return 0
        if self.duration_only and self.value:
            return .98
        if not chars:return 0
        # A field and a number separated by a contrast can refer to different records.
        if self.value and self.field and self.field in t and not any(
            self.field in c and re.search(self.value,c)
            for c in re.split(r'[；;。！？]|[，,](?:而|但|另|至于)',t)):
            return 0
        if self.strict and self.field and self.field not in t and self.field not in ('最高','最低'):
            if len(set(self.field)&chars)<2:return 0
        if self.field and self.field not in t and not (set(self.field)&chars):
            if self.strict or (self.value and (len(matches)<2 or density<.51)) or (not self.value and density<.59):return 0
        if self.strict and len(self.terms)>=4 and density<.48:return 0
        if len(self.terms)>=4 and not matches and density<.57:return 0
        return density+(.12 if self.value and not self.field and matches else 0)+min(.55,len(matches)*.12)+(.22 if self.field and self.field in t else 0)

def _without_timestamp(text):
    return re.sub(r'(?:\d{4}年)?\d+月\d+[日号]|\d+时\d+分(?:\d+秒)?|\d{4}年',' ',text)


def recover(need,items):
    """Requery full in-scope sentences by field coverage, ignoring first-pass rank."""
    ranked=[]
    if need.duration_only:
        # A bare duration has no independent field name. Multiple numbers or
        # timeline-only evidence cannot resolve its subject.
        seen={m[0] for _,_,t in items for m in re.finditer(need.value,_without_timestamp(norm(t)))}
        if len(seen)!=1:return []
    for i,j,t in items:
        rank=need.support(t)
        if need.value==_NUM and need.field and need.field not in norm(t):
            continue
        if rank>=(.76 if need.constrained else .57) and (need.value or len(need.terms)>=2):
            ranked.append((rank,i,j,t))
    return sorted(ranked,key=lambda x:-x[0])



def unverified_reading(query,answer,sources):
    """Verify explicit counts and percentage claims outside extractive routes."""
    refs={int(n) for n in re.findall(r'\[([1-5])\]',answer)}
    if not refs:return False
    cited=' '.join(norm(src['text'])for i,src in enumerate(sources,1)if i in refs)
    clean=norm(re.sub(r'\[\d+\]','',answer))
    if re.search('差|倍|合计|平均|总和|共计|求和|换算|增加|减少|增长|下降|比.+多|比.+少',query):
        return False
    for val in re.findall(r'(?<![.\d])\d+(?:\.\d+)?%',clean):
        if not re.search(r'(?<![.\d])'+re.escape(val),cited):return True
    for unit in re.findall(r'(?:多少|几)('+_UNITS+')',norm(query)):
        if unit in ('度','种','名','位','人','项','家','组','套','年'):continue
        pattern=_NUM+r'\s*'+re.escape(unit)
        if re.search(r'\d+',clean) and not re.search(pattern,clean) and not re.search(pattern,cited):
            return True
    return False
