"""Bind a measurement to its adjacent field and constraints, without a topic dictionary."""
import re
from knowledge_matrix import clean,pairs
from knowledge_answers import INSUFFICIENT
from knowledge_witness import Need

_INTERVAL=re.compile(r'(?<!\d)(\d+)(?:-|—|–|到|至|~)(\d+)([一-龥])')
def compact(s):
    return _INTERVAL.sub(r'\1~\2\3',clean(s)).replace('的','')
def conflicts(q,s):
    for m in _INTERVAL.finditer(q):
        if m[0] not in s:return True
    # An explicit lower/upper bound, including its classifier, is part of the field.
    for bound in re.findall(r'(?:\d+|[一二三四五六七八九十百千万]+)[一-龥]及以[上下]',q):
        if bound not in s:return True
    return False

def focus(q):
    # Select a suffix immediately before the value slot. A compound unit or a
    # new limiting clause after that slot cannot be discharged by the parent total.
    head,_,tail=re.split(r'(多少|几[个种次项人]|有多大)',q,maxsplit=1)
    head=re.sub(r'(?:为|是|约|有|达|共|又|能|具体|一共|大约)+$','',head)
    return head,tail.rstrip('吗呢啊了')

def constrained(q,body):
    if conflicts(q,body):return True
    if any(w not in body for w in re.findall('(?:本|上|下|今|去|明|当)(?:个月|季度|月|周|年度|年)',q)):return True
    if '多少' not in q:return False
    head,tail=focus(q)
    if len(tail)>=3 and not re.search('分别|各自|还是|[?？,;]|左右|为单位',tail):
        core=re.sub(r'^(?:个人|个|人|是|属于|用|在|从|通过|进行|按|了|中|不同|为|这[个一]|其中)+','',tail)
        if len(core)>=2 and core not in body and len(pairs(core)&pairs(body))<max(1,len(pairs(core))*.5):return True
    if re.search('(?:从|由).+?(?:到|往|向)',head):
        origin=re.search('(?:从|由)(.{2,10}?)(?:到|往|向)',head)[1]
        if origin not in body:return True
    return False

def match(goal,ids,sources,answer):
    from knowledge_subqueries import _sentences,_render
    q=compact(goal)
    if answer!=INSUFFICIENT:
        if constrained(q,compact(answer)):return INSUFFICIENT
        return answer
    if not ids or not re.search('多少|几[个次人项]|哪|什么|如何',q):return answer
    if re.search('合计|之差|相差|一共|总和|加起来|为什么|最高|最低|最大|最小|具体|精确|[?？]',q):return answer
    terms=re.findall('“([^”]+)”',q)
    head,tail=focus(q) if re.search('多少|几[个种次项人]',q) else (q,'')
    need=Need.parse(q)
    pool={}
    for i in ids:
        for j,t in enumerate(_sentences(sources[i-1])):
            s=compact(t)
            if constrained(q,s) or any(m not in s for m in terms+list(need.qualifiers)):continue
            if len(terms)>=2 and re.search('指|称为|定义|叫做',s):
                pool[s]=(len(terms)+4,i,j,t)
                continue
            if not re.search('多少|几[个种次项人]',q):continue
            for m in re.finditer(r'(?<![\d.])\d+(?:\.\d+)?',s):
                left=re.sub(r'(?:为|是|有|共|达|达到|计)$','',s[:m.start()])
                if not left:continue
                width=max((n for n in range(3,min(len(head),len(left),20)+1) if head.endswith(left[-n:])),default=0)
                if not width:continue
                if tail and not re.match(re.escape(tail),s[m.end():]):continue
                if re.search(r'率$',head) and not s[m.end():].startswith('%'):continue
                if re.search(r'[-~—至到]$',left):continue
                pool[s]=(width,i,j,t)
    best=sorted(pool.values(),key=lambda x:-x[0])
    if not best or len(best)>1 and best[0][0]==best[1][0]:return answer
    return _render(goal,best[:1],sources)
