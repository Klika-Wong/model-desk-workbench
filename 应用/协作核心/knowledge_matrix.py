"""Bind each question to its own original witnesses. No model-generated text is evidence."""
from dataclasses import dataclass
import re
from decimal import Decimal
from knowledge_answers import INSUFFICIENT, UNCITED
from knowledge_witness import Need, norm
from knowledge_verify import grid

_REF = re.compile(r'\[(\d+)\]')
_TITLE = re.compile('《([^》]+)》')
_NUMBER = re.compile(r'(?<![\d.])[-+]?\d+(?:\.\d+)?(?:%|°c|小时|分钟|秒|千米|公里|毫米|厘米|公斤|千克|年|月|日|天|米|元|次|件|个|条|分|人)?')
_CLOCK = re.compile(r'(?<!\d)([01]?\d|2[0-3])(?:时|:)([0-5]?\d)(?:分|(?=\D|$))')
_MEASURE = re.compile(r'(?<![.\d])(-?\d{1,14}(?:\.\d{1,6})?)\s*(°c|℃|kg|cm|mm|分钟|秒|千米|公里|毫米|厘米|公斤|千克|米|元|件|次|人|分)')
_REL = re.compile(r'相差|差多少|比.+(?:多|少|高|低|长|短|快|慢)多少|合计|加起来|总和')
_LIMIT = re.compile(r'约|大约|超过|至少|至多|以上|以下|[<>≤≥±~～—]|[0-9][-至到][0-9]|不(?:得)?[少多低高大小]于')
_NEG = re.compile(r'禁止|严禁|不能|不得|不准|无需|不可|不允许|切勿')
def clean(s):
    return re.sub(r'\s+','',norm(s))

def pairs(text):
    return {m[i:i+2] for m in re.findall('[一-龥a-z0-9]+',norm(text)) for i in range(len(m)-1)}

@dataclass(frozen=True)
class Cell:
    name:str
    goal:str
    allowed:tuple
    valid:tuple
    missing:tuple

def matrix(jobs,sources,answers):
    if len(jobs)!=len(answers):raise ValueError('分问数不一致')
    rows=[]
    for (_,goal,name,allowed),answer in zip(jobs,answers):
        valid=[]
        missing=[]
        for line in answer.splitlines():
            refs=_REF.findall(line)
            if not refs:continue
            claim=line.rsplit('[',1)[0].strip()
            ref=int(refs[-1])
            if ref not in allowed or not 1<=ref<=len(sources):
                missing.append('scope')
                continue
            text=sources[ref-1]['text']
            if not claim or clean(claim) not in clean(text):
                missing.append('quote')
                continue
            valid.append((ref,claim))
        if not valid:missing.append('evidence')
        if re.search('多少钱|多少元|多少万元|售价|单价',goal) and not any(
                re.search(r'[\d一二三四五六七八九十百千万]+(?:\.\d+)?(?:人民币|美|欧|日|港|万)?元|[￥$¥]\d+|免费|免收',clean(t))
                for _,t in valid):
            missing.append('unit')
        rows.append(Cell(name,goal,tuple(allowed),tuple(valid),tuple(missing)))
    return rows

def _one_value(lines):
    seen=set()
    for line in lines:
        text=clean(line)
        for m in _MEASURE.finditer(text):
            if _LIMIT.search(text[max(0,m.start()-6):m.end()+3]):return None
            seen.add((Decimal(m[1]),m[2]))
    if len(seen)==1:return next(iter(seen))

def compute(question,rows):
    """Use only uniquely grounded values. Do not infer a date rollover or a unit conversion."""
    if not rows or any(r.missing for r in rows):return ''
    q=clean(question)
    if len(rows)==1 and re.search(r'(?:相隔|间隔|过了|历时|相差|间隔了|共用|用了).*分钟',q):
        clocks={}
        dates=set()
        for _,text in rows[0].valid:
            s=clean(text)
            dates.update(re.findall(r'(?:\d{4}年)?\d+月\d+日',s))
            if re.search(r'翌日|次日|第二天|跨天|次晨|昨天|明天|约|秒',s) and _CLOCK.search(s):return ''
            for m in _CLOCK.finditer(s):
                clocks[60*int(m[1])+int(m[2])]=m[0]
        if len(clocks)==2 and len(dates)<=1:
            start,end=sorted(clocks)
            if end-start<=720:
                return f'{clocks[start]}与{clocks[end]}相隔{end-start}分钟。'
        return ''
    if not _REL.search(q):return ''
    if len(rows)==1:
        texts=[clean(t) for _,t in rows[0].valid]
        vals=[(Decimal(m[1]),m[2])for t in texts for m in _MEASURE.finditer(t)]
        if len(vals)!=2 or any(_LIMIT.search(t)for t in texts):return ''
        # Within a document both operands must have distinct labels present in the query.
        labels=[re.split('[，,;。()、]',t[max(0,m.start()-12):m.start()])[-1] for t in texts for m in _MEASURE.finditer(t)]
        keys=[pairs(l)&pairs(q)for l in labels]
        if any(not(k-keys[1-i])for i,k in enumerate(keys)):return ''
    else:
        vals=[]
        for r in rows:
            field=re.split('(?:是|有|为)?多少|几',r.goal)[0].strip()
            selected=[t for _,t in r.valid if not field or clean(field) in clean(t)]
            vals.append(_one_value(selected))
        if any(x is None for x in vals):return ''
    if len({u for x,u in vals})!=1:return ''
    unit=vals[0][1]
    wanted=re.search(r'多少(件|元|人|次|米|公里|厘米|毫米|公斤|千克|分钟|秒|分|摄氏度)',q)
    if wanted and wanted[1].replace('摄氏度','°c')!=unit:return ''
    if re.search('合计|加起来|总和',q):
        if unit=='°c':return ''
        return '合计'+format(sum(x for x,u in vals),'f')+unit+'。'
    if len(vals)==2:
        x,y=[v[0]for v in vals]
        return f'两项相差{abs(x-y):f}{unit.replace("°c","℃")}。'
    return ''

def combine(question,jobs,sources,answers):
    rows=matrix(jobs,sources,answers)
    blocks=[]
    for n,(job,row,answer) in enumerate(zip(jobs,rows,answers),1):
        label=re.sub(r'\[(\d+)\]',r'〔\1〕',job[0])
        value=INSUFFICIENT if row.missing else answer
        blocks.append((f'第{n}问（{label}）\n' if len(rows)>1 else '')+value)
    conclusion=compute(question,rows) if len(rows)==1 or not any(_REL.search(j[0]) for j in jobs) else ''
    if conclusion and not _REF.search(blocks[0].splitlines()[0]) and len(rows)==1:
        # Keep an existing validated, directional calculation.
        conclusion=''

    if len(rows)>1 and joint_spec(question) and not conclusion:
        return '\n\n'.join(blocks)+'\n\n缺少可唯一核实的数值，无法合并计算。'
    return (conclusion+'\n' if conclusion else '')+'\n\n'.join(blocks)

def _verify_claim(claim,texts):
    """A claim with a number must match the cited fact locally, not a global bag of numbers."""
    def canon(s):
        return re.sub(r'(?<=\d)mm(?![a-z])','毫米',re.sub(r'(?<=\d)cm(?![a-z])','厘米',clean(s)))
    text=canon(claim)
    if not text:return False
    docs=[canon(t)for t in texts]
    if any(text in d for d in docs):return True
    statements=[s for d in docs for s in re.split('[。！？;\\n]',d) if s]
    tokens=pairs(text)
    if tokens and not any(tokens & pairs(s) for s in statements):return False
    for num in _NUMBER.finditer(text):
        key=num[0]
        context=pairs(text[max(0,num.start()-15):num.end()+12])-pairs(key)
        if not any(key in {m[0]for m in _NUMBER.finditer(s)} and
                   (not context or context & pairs(s)) for s in statements):
            return False
    if not _NEG.search(text) and tokens:
        closest=max(statements,key=lambda s:len(tokens&pairs(s)),default='')
        if _NEG.search(closest) and text in _NEG.sub('',closest):return False
    if _NEG.search(text) and not any(_NEG.search(s) and pairs(s)&tokens for s in statements):
        return False
    if re.search('由于|导致|因此|所以|为了|从而|使得|于是|这说明',text) and len(tokens)>5:
        if max((len(tokens & pairs(s))for s in statements),default=0)<.42*len(tokens):return False
    return True

def consistent(question,answer,sources):
    if not answer or answer in (INSUFFICIENT,UNCITED):return False
    refs={int(n)for n in _REF.findall(answer)}
    if not refs or not all(1<=i<=len(sources)for i in refs):return False
    required=set(_TITLE.findall(question))
    if not required<={sources[i-1]['title']for i in refs}:return False
    prose=_REF.sub('',answer).strip()
    if clean(prose).strip('？?。')==clean(question).strip('？?。'):return False
    if len(refs)>1 and not required:
        salience=pairs(prose)-pairs('资料内容根据报道问题答案关于这次可以显示')
        if any(len(salience & pairs(sources[i-1]['text']))<min(2,len(salience)) for i in refs):return False
    if not _REL.search(question) and len(refs)>1 and not required:
        if any(not (pairs(prose)&pairs(sources[i-1]['text'])) for i in refs):return False
    for line in answer.splitlines():
        local={int(n)for n in _REF.findall(line)} or refs
        body=_REF.sub('',line).strip()
        if not body:continue
        texts=[sources[i-1]['text']for i in local]
        if any(clean(body)in clean(t)for t in texts):continue
        for claim in re.split(r'[。！？\n]',body):
            if not claim.strip() or clean(claim)==clean(question).strip('？?。'):continue
            if not _verify_claim(claim,texts):return False
    return True

def fallback(question,sources):
    """Extract an exact passage only when anchored, with no invented facts or new calls."""
    if not sources or _REL.search(question) or len(_TITLE.findall(question))>1:return INSUFFICIENT
    if any(grid(s['text'])for s in sources):return INSUFFICIENT
    from knowledge_subqueries import _options, _render, _split
    if len(_split(question))!=1:return INSUFFICIENT
    asked=_TITLE.findall(question)
    ids=[i for i,s in enumerate(sources,1) if not asked or s['title'] in asked]
    if not ids:return INSUFFICIENT
    q=_TITLE.sub('',question).strip('？? ')
    need=Need.parse(q)
    opts=_options(q,ids,sources)
    if not opts:return INSUFFICIENT
    best=opts[0]
    if best[0]<4.0 or len(need.pairs & pairs(best[3]))<2:return INSUFFICIENT
    if need.support(best[3])<.86:return INSUFFICIENT
    if len(opts)>1 and opts[1][1]!=best[1] and opts[1][0]>.89*best[0]:return INSUFFICIENT
    # Reject a document that only repeats the question's topic. Retain close
    # matches for complementary clauses but never use an unrelated second source.
    candidates=[x for x in opts[1:5] if x[1]==best[1] and x[0]>=best[0]*.54]
    return _render(q,[best]+candidates[:2],sources)



def clock_answer(goal,allowed,sources):
    if not re.search(r'(?:相隔|间隔|过了|历时|相差|共用|用了).*分钟',goal):return ''
    from knowledge_subqueries import _sentences
    matches=[(i,t)for i in allowed for t in _sentences(sources[i-1])if _CLOCK.search(clean(t))]
    if len(matches)>2 or len({i for i,t in matches})!=1:return ''
    if any(not(pairs(goal)&pairs(t))for i,t in matches):return ''
    row=Cell('',goal,tuple(allowed),tuple(matches),())
    if not compute(goal,[row]):return ''
    return '\n'.join(f'{t} [{i}]' for i,t in matches)


def joint_spec(question):
    """Limit shared arithmetic to explicit names and a nonempty common field."""
    subjects=re.match(r'^((?:《[^》]+》(?:和|与|及|、|，|,)?){2,4})的?([^《》？?；;。]+?)(合计|相差|加起来|总和)(?:为|是)?多少([^？?]*)[？?]?$',question)
    if not subjects:return None
    names=_TITLE.findall(subjects[1])
    field=subjects[2].strip('的，, ')
    if len(set(names))!=len(names) or len(field)<2:return None
    return ['《'+name+'》'+field+'是多少'+subjects[4] for name in names]
