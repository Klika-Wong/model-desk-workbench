"""Check coverage locally; never import witnesses from another subquestion."""
import re
from knowledge_matrix import clean,pairs,_TITLE
from knowledge_answers import INSUFFICIENT
from knowledge_witness import Need
from knowledge_passages import paragraphs

def split_fields(goal):
    # Preserve a shared predicate for paired subjects in one document.
    m=re.search(r'([一-龥]{2,7})(?:和|与|、)([一-龥]{2,7}?)分别(?:是|有|用|为|在)',goal)
    return m.groups() if m else ()

def complete(goal,ids,sources,answer):
    from knowledge_subqueries import _sentences,_render
    if not ids:return answer
    q=clean(goal)
    need=Need.parse(q)
    body=clean(answer)
    fields=split_fields(q)
    enumeration=re.search('哪些|哪几|哪[一二三四五六七八九十两0-9]+[种项类个组段步部分]|分别列|列举|几种|几类',q)
    small_unit=re.search('多少(克|千克|公斤|厘米|毫米|分钟|秒|公里|千米|小时|米|升|毫升)$',q)
    if '哪一' in q and not re.search('哪些|哪几|分别',q):enumeration=None
    if not (fields or enumeration or small_unit and answer==INSUFFICIENT):return answer
    if need.strict and not fields and not (small_unit and re.match('单[件个]|每[个件只]',q)):return answer
    keys=pairs(re.sub('哪些|哪几|分别|具体|什么|多少|几个|几种|介绍|资料|文中',' ',q))
    options=[]
    for i in ids:
        source=sources[i-1]
        for para in paragraphs(source['text']):
            lines=list(_sentences(dict(source,text=para)))
            for j,t in enumerate(lines):
                s=clean(t)
                if any(v not in s for v in need.qualifiers):continue
                if any(v not in s for v in re.findall('“([^”]+)”',q)):continue
                overlap=keys & pairs(s)
                if fields:
                    if answer==INSUFFICIENT:continue
                    for field in fields:
                        if field in s and re.search(re.escape(field)+r'(?:是|为|用|在|采用|有|[^,。]{1,9},(?:是|为|用|采用))',s):
                            if s not in body and len(t)<180:options.append((len(overlap),i,j,t))
                elif enumeration:
                    if not re.search('分为|包括|分别是|分别为|由.+组成|分[一-龥]+、|有.+、',s):continue
                    if not re.search('、|以及|和|与',s):continue
                    if s in body:continue
                    count=re.search('哪([一二三四五六七八九十两0-9]+)([个种项类组段步])',q)
                    if count and count[1]+count[2] not in s and len(re.findall('、|和|与',s))<2:continue
                    if re.search(r'分别(?:为|是).{0,20}\d',s) and not re.search('多少|几[米克]|数值',q):continue
                    local=pairs(''.join(lines[max(0,j-2):j]))
                    if len(overlap | (local & keys))<2:continue
                    if len(overlap)<2 and not count:continue
                    if not overlap and not any(v in s for v in re.findall('种|项|类|组|轮|级',q)):continue
                    options.append((len(overlap)+len(local&keys)*.45,i,j,t))
                elif small_unit:
                    unit=small_unit[1]
                    if not re.search(r'(?<![\d.])\d+(?:\.\d+)?'+unit+'(?![/每])',s):continue
                    anchor=re.split('的|单个|每个|单件|每件|一个|每只',q[:small_unit.start()])[-1]
                    if len(anchor)<2 or not (anchor in s or (anchor[:-1] in s and re.search(re.escape(anchor[-1])+r'(?:约|为|达)?\d',s))):continue
                    if len(anchor[:-1])<2 and len(keys - pairs('单个每个每件单件每只'))>2 and not overlap:continue
                    options.append((1,i,j,t))
    if not options:return answer
    options.sort(key=lambda x:-x[0])
    if fields:
        picks=options[:2]
        if not all(w in body+''.join(p[3]for p in picks)for w in fields):return answer
    else:
        if len(options)>1 and options[0][0]==options[1][0] and options[0][3]!=options[1][3]:return answer
        picks=options[:1]
    extra=_render(goal,picks,sources)
    if extra==INSUFFICIENT or clean(extra) in body:return answer
    if answer==INSUFFICIENT:return extra
    return answer+'\n'+extra

def verify_titles(question,sources,answer):
    """A single joint claim must cite each named document and have local lexical support."""
    titles=set(_TITLE.findall(question))
    if len(titles)<2 or answer==INSUFFICIENT:return answer
    refs={int(x)for x in re.findall(r'\[(\d+)\]',answer)}
    if not refs or not all(1<=i<=len(sources) for i in refs):return INSUFFICIENT
    if not titles<={sources[i-1]['title']for i in refs}:return INSUFFICIENT
    for title in titles:
        docs=[s for s in sources if s['title']==title]
        if len({d['path']for d in docs})!=1:return INSUFFICIENT
        covered=False
        for line in answer.splitlines():
            for n in re.findall(r'\[(\d+)\]',line):
                s=sources[int(n)-1]
                if s['title']!=title:continue
                prose=re.sub(r'\[\d+\]|《[^》]*》','',line)
                if pairs(prose)&pairs(s['text']) or clean(prose).strip('。') in clean(s['text']):covered=True
        if not covered:return INSUFFICIENT
    return answer
