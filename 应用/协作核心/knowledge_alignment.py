"""Find local witnesses by grammatical role and by the shape of the requested value."""
import re
from decimal import Decimal
from knowledge_answers import INSUFFICIENT
from knowledge_matrix import clean, pairs, _TITLE, _LIMIT, _MEASURE, _REL
from knowledge_witness import Need
from knowledge_verify import grid

# A question word can identify a grammatical role even if it contributes no
# useful tokens for ranking. These patterns contain no document or entity names.
_PLACE=re.compile('在哪|何处|哪里|哪儿|什么地方|什么场地|哪座|哪个地点|同一地点|同一个地点|地点|场所|场馆')
_LOC=re.compile(r'(?:设在|位于|安排在|定在|设置在|坐落于|在)([^，。;:！？\n]{2,42}?)(?:举行|进行|举办|开展|召开|开幕|落成|[。;，])')
_N=r'(?:[0-9]+(?:\.[0-9]+)?|[一二三四五六七八九十百千万两]+)'
_LIMITS={'上限':r'最多|最高|最大|至多|不(?:得|能)?(?:高于|超过|多于)|以内|≤',
         '下限':r'最少|最低|最小|至少|不(?:得|能)?(?:低于|少于)|以上|≥'}

def _scope(q):
    # A question about a named entity must not acquire facts from its siblings.
    return re.sub(r'^(?:里|中|的|按原文|文中|关于|请问|查看|这篇文章|里面|这里|在|从)+','',q.strip(' ，,？?'))

def _pool(ids,sources):
    from knowledge_subqueries import _sentences
    for i in ids:
        texts=list(_sentences(sources[i-1]))
        for j,t in enumerate(texts):
            yield i,j,t,texts

def _loose(q):
    return re.sub('(?:原文|文中|资料|哪一|哪些|什么|如何|怎么|是否|一共|多少|几[个种]|给出|表示|具体|分别|问题|的|([，,？?]))',' ',q)

def support(q,ids,sources):
    """Rank by explicit types, rejecting a missing attribute rather than matching a topic."""
    q=_scope(clean(q))
    if not ids or not q:return []
    need=Need.parse(q)
    quoted=re.findall(r'[“「]([^”」]+)[”」]',q)
    unit=re.search(r'(?:几|多少)([a-z]{1,4}\b|[毫千厘公]?[米克升]|秒|分钟|小时|码|元|次|位|名|只|件|分|条)',q)
    keypairs=pairs(_loose(q))
    limit=next((v for k,v in _LIMITS.items() if k in q),None)
    when=re.search('哪一天|哪天|何日',q)
    ordinal=re.search('第几(?:位|名|个)',q)
    candidates=[]
    for i,j,t,lines in _pool(ids,sources):
        s=clean(t)
        if any(clean(w) not in s for w in quoted):continue
        if any(num not in s for num in re.findall(r'(?<!\d)\d{2,}(?!\d)',q)):continue
        common=keypairs & pairs(s)
        if not common:continue
        if any(x not in s for x in need.qualifiers):continue
        typed=False
        if _PLACE.search(q):
            loc=_LOC.search(s)
            if not loc:continue
            if loc[0].startswith('在') and loc[0][-1] in '。;，':continue
            category=re.search(r'哪[所家座个间处]([一-龥]{2,6})$',q)
            if category and category[1] not in loc[1]:continue
            typed=True
        elif limit:
            if not (re.search(limit,s) and re.search(_N,s)):continue
            typed=True
        elif ordinal:
            if not re.search('第'+_N+'[名个位]',s):continue
            typed=True
        elif unit:
            u=unit[1]
            if not re.search(_N+r'\s*'+u,s):continue
            typed=True
        elif when:
            if not re.search(r'\d+月\d+日|(?:之|[前后近])[一二三四五六七八九十0-9]+[天日]|当天|当日|次日',s):continue
            typed=True
        elif '范围' in q:
            if not re.search(r'[a-z]*\d+[^，。]{0,3}[至到~—-][a-z]*\d+',s):continue
            typed=True
        elif re.search(r'\d{2,}',q) and re.search('是否|还是|吗',q) and re.search('如|若|则',s) and not need.value:
            typed=True
        elif re.search(r'最[短长大小低高]',q):
            if not re.search(r'最[短长大小低高]|至少|至多|不[得能]?[多少高低]于',s):continue
            if not re.search(_N,s):continue
            typed=True
        if not typed:continue
        if need.field and need.field not in s and need.strict and not (limit or when or '范围' in q or _PLACE.search(q)):continue
        if unit and not need.strict and need.field and need.field not in s and len(common)<2:continue
        if len(common)<2 and len(keypairs)>4 and not _PLACE.search(q) and not ordinal and not (re.search('间隔|时长',q) and re.search(_N+'(?:秒|分钟|小时|天)',s)):continue
        # A place-name question often repeats only the title. Keep an explicit
        # venue phrase over an earlier historical reference if the question dates agree.
        score=len(common)+.4*len(set(q)&set(s))
        if _PLACE.search(q):
            if re.search('举行|举办|设在|位于|召开',s):score+=2
            if re.search('未能|取消|无法',s):score-=6
            if re.search('将于|定于',s):score+=2
        candidates.append((score,i,j,t))
    return sorted(candidates,key=lambda c:-c[0])

def align(goal,ids,sources,current):
    """Only replace a refusal with a witnessed claim or fill a missing typed slot."""
    from knowledge_subqueries import _render
    q=_scope(clean(goal))
    if not q or not ids:return current
    body=clean(re.sub(r'\[\d+\]','',current))
    # Constrain counts by the requested classifier, not any number in a sentence.
    cm=re.search('多少([一-龥]{1,6}?)(?:吗|呢)?$',q)
    if cm and len(cm[1])>=2 and q.endswith(('吗','呢')) and cm[1] not in body:
        return INSUFFICIENT
    if cm and len(cm[1])==1 and cm[1] not in '钱倍大长高厚重宽' and current!=INSUFFICIENT and not re.search(_N+('(?:度|°)' if cm[1]=='度' else cm[1]),body):
        return INSUFFICIENT
    if re.search(r'([一-龥])没\1|有没有|查一?下',q):
        obj=re.split('没有|查一?下|没.',q)[-1].rstrip('吗呢')[-2:]
        if len(obj)==2 and obj not in body:return INSUFFICIENT
    if re.search('哪位|是谁|叫什么',q):
        for marker in re.findall(r'\d+[号位名]',q):
            if marker not in body:return INSUFFICIENT
    if current!=INSUFFICIENT and not _PLACE.search(q):return current
    if '有没有' in q or '没写' in q or '没提' in q:return current
    opts=support(q,ids,sources)
    if not opts:return current
    if len(opts)>1 and opts[0][0]==opts[1][0] and opts[0][1]!=opts[1][1]:return current
    best=opts[0]
    if _PLACE.search(q):
        if best[0]<3 or clean(best[3]) in body:return current
        if current!=INSUFFICIENT:
            extra=_render(q,[best],sources)
            return current if extra==INSUFFICIENT else current+'\n'+extra
    return _render(q,[best],sources)

def shared_location(q,sources):
    """Select a common locative complement only if the text agrees across every named document."""
    names=list(dict.fromkeys(_TITLE.findall(q)))
    if len(names)<2 or not re.search('同一|是否都|是不是都',q) or not _PLACE.search(q):return ''
    if re.search('多少|几[位名条个天]|相差|费用|编号|具体日期',q):return ''
    found={}
    for title in names:
        ids=[i for i,s in enumerate(sources,1)if s['title']==title]
        if len({sources[i-1]['path'] for i in ids})!=1:return ''
        for i,j,t,_ in _pool(ids,sources):
            for m in _LOC.finditer(t):
                key=m[1]
                if len(key)>=4 and not re.search(r'\d|以前|之后|同时|开始|期间',key):
                    found.setdefault(key,{})[title]=(i,t)
    agreed=[(name,group) for name,group in found.items() if len(group)==len(names)]
    if len(agreed)!=1:return ''
    name,group=agreed[0]
    requested=re.findall('在([^？?，。]{4,})[？?]',q)
    if requested and not all(w.lstrip('了') in name for w in requested):return ''
    return '各篇记载的地点相同，均为'+name+'。\n'+'\n'.join(
        group[k][1]+f' [{group[k][0]}]' for k in names)

def relative_difference(question,sources):
    """Verify both labels in a single enumeration before computing a difference."""
    q=clean(_TITLE.sub('',question))
    if not re.search(r'比.+[多少长短高低]多少',q):return ''
    side=re.split('比(?!赛|例|较)',q)
    if len(side)!=2:return ''
    field=[pairs(_loose(p))for p in side]
    titles=_TITLE.findall(question)
    if len(titles)>1 or len({s['path'] for s in sources if s['title'] in titles})>1:return ''
    result=[]
    for i,j,t,_ in _pool([i for i,s in enumerate(sources,1) if (not titles and s['path']==sources[0]['path']) or (titles and s['title']==titles[0])],sources):
        text=clean(t)
        if _LIMIT.search(text) or re.search('每|/|％|%',text):continue
        hits=[[],[]]
        for m in _MEASURE.finditer(text):
            label=re.split('[，,;。()、:]',text[:m.start()])[-1][-10:]
            for n in (0,1):
                if pairs(label)&(field[n]-field[1-n]):
                    hits[n].append((Decimal(m[1]),m[2]))
        if all(len(v)==1 for v in hits) and hits[0][0][1]==hits[1][0][1]:
            (a,u),(b,_)=hits[0][0],hits[1][0]
            asked=re.search('多少([一-龥a-z]+)',q)
            if asked and not asked[1].startswith(u):continue
            result.append((i,t,a,b,u))
    if len(result)!=1:return ''
    i,t,a,b,u=result[0]
    return f'两项相差{abs(a-b):f}{u}。\n{t} [{i}]'

def finish(question,sources,answer):
    if any(grid(s['text'])for s in sources):return answer
    if _REL.search(question) and not re.search('[？?；;].+',question):
        diff=relative_difference(question,sources)
        if diff:return diff
        if re.search(r'比.+[多少长短高低]多少',question) and not re.search('相差|之差',answer):
            return INSUFFICIENT
    requested=set(_TITLE.findall(question))
    if len(requested)<2:return answer
    agreed=shared_location(question,sources)
    if agreed:return agreed
    refs={int(n)for n in re.findall(r'\[([1-5])\]',answer)}
    if not requested<={sources[n-1]['title']for n in refs if n<=len(sources)}:
        return INSUFFICIENT
    return answer
