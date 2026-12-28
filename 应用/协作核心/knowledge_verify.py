"""Evidence checks for local short answers. No access outside the retrieved snapshot."""
import re
from decimal import Decimal, localcontext
from knowledge_answers import INSUFFICIENT
from knowledge_constraints import normalize, conflict
from knowledge_rank import terms

SUM = r"合计|共计|一共|总共|加起来|之和|总和|求和|总计"
DIFF = r"相差|差值|差多少|差额|差距|之差"
AVG = r"平均值?|均值"
OTHER = r"同比|增长|%|百分|比例|占比|中位|方差|比率|相乘|乘积|翻倍|除以|减去|多出|少了|几倍|最多|最少|扣除|加权|高出|分别合计"
ARCHIVE = re.compile(r"仅供?参考|仅作.{0,6}参考|已废止|不再适用|已失效|旧版|已作废|历史记录|已取消的|旧规|过期版本|原规定")
MARK = re.compile(r"哪|谁|多少|何时|几[年月天次]|什么|怎样|怎么|如何|何处|多久|吗[？?]?")


def grid(text):
    """Refuse malformed or multiple tables. Don't silently collapse repeated headers."""
    lines=[x.strip() for x in text.splitlines() if '|' in x]
    if len(lines)<3 or any('\\|' in x for x in lines):
        return []
    rows=[[s.strip() for s in x.strip().removeprefix('|').removesuffix('|').split('|')] for x in lines]
    headers=rows[0]
    if len(headers)<3 or len(set(headers))!=len(headers) or not all(headers):
        return []
    if any(len(r)!=len(headers) for r in rows):
        return []
    if not all(re.fullmatch(r":?-{2,}:?",s) for s in rows[1]):
        return []
    if any(all(re.fullmatch(r":?-{2,}:?",s) for s in r) for r in rows[2:]):
        return []
    return [dict(zip(headers,r)) for r in rows[2:]]


def _render(x):
    return format(x.normalize(),'f')


def resolve(query, table):
    """Bind keys together before looking up rows. Never form their Cartesian product."""
    if not table:
        return None
    cols=list(table[0])
    if len(cols)<3:
        return None
    a,b=cols[:2]
    if missing_attribute(query,' '.join(cols)):
        return INSUFFICIENT
    fields=[k for k in cols[2:] if k in query and not any(k!=j and k in j and j in query for j in cols[2:])]
    operations=[op for op in (SUM,DIFF,AVG) if re.search(op,query)]
    if re.search(OTHER,query) or len(operations)>1:
        return INSUFFICIENT
    if re.search("更高|更低|哪.*最|超过|能否|如何|为何|是否|满足|哪个更|哪.*更|排名|排序|筛选|各自的总",query):
        return None
    if not fields:
        return INSUFFICIENT if operations or missing_attribute(query,' '.join(cols)) else None
    def locate(k):
        vals={row[k] for row in table if row[k] and row[k] in query}
        if not vals:
            return []
        token='|'.join(map(re.escape,sorted(vals,key=lambda v:(-len(v),v))))
        return [(m.start(),m.end(),m[0]) for m in re.finditer(token,query)]
    left,right=locate(a),locate(b)
    if not left or not right:
        return INSUFFICIENT if operations else None
    # Explicit adjacent pairs take precedence. Allow a single shared qualifier.
    pairs=[]
    if len(left)==len(right):
        spans=sorted(left+right)
        for i in range(0,len(spans),2):
            x,y=spans[i:i+2]
            if x[1]>y[0] or (x in left)==(y in left):
                return INSUFFICIENT
            if not re.fullmatch(r"[\s·/，,:：、的()（）\-]*",query[x[1]:y[0]]):
                return INSUFFICIENT
            pairs.append((x[2],y[2]) if x in left else (y[2],x[2]))
    elif len(left)==1 or len(right)==1:
        pairs=[(x[2],y[2]) for x in left for y in right]
    if not pairs or len(pairs)>8 or len(set(pairs))!=len(pairs):
        return INSUFFICIENT
    if len(pairs)<2 and (operations or re.search("对比|比较|两组|两行|两处",query)
                          or re.search("与|以及|和",query.split(fields[0])[0].replace(pairs[0][0],"").replace(pairs[0][1],""))):
        return INSUFFICIENT
    if operations:
        # Don't total just two known keys when the user asked for a third unknown row.
        residue=query
        for x,y in pairs:
            residue=residue.replace(x,'').replace(y,'')
        for k in cols:
            residue=residue.replace(k,'')
        counts=dict(zip("一二三四五六七八两", [1,2,3,4,5,6,7,8,2]))
        count_pattern=r"(?:这|上面|以上)?([一二三四五六七八两1-8])(?:项|个|组|行|处|地|条|站|家|笔)"
        for n in re.findall(count_pattern,residue):
            if (int(n) if n.isdigit() else counts[n])!=len(pairs):
                return INSUFFICIENT
        residue=re.sub(count_pattern,"",residue)
        residue=re.sub(SUM+'|'+DIFF+'|'+AVG+r'|请问|帮我|分别|请计算|计算|一下|多少|求出|数据|一共|加上|以及|[与和及的为是有、，,：:？?。/（）()\s中共把请算在]', '',residue)
        if re.search(r"[\u3400-\u9fff]{2,}|[a-zA-Z0-9]",residue):
            return INSUFFICIENT
    selected=[]
    for key in pairs:
        hits=[r for r in table if (r[a],r[b])==key]
        if len(hits)!=1 or any(hits[0][c].casefold() in ('','-','—','/','未知','暂无','缺失','null','n/a') for c in fields):
            return INSUFFICIENT
        selected.append(hits[0])
    lines=['，'.join(k+'为'+r[k] for k in [a,b]+fields)+' [1]' for r in selected]
    if not operations:
        return '\n'.join(lines)
    if len(fields)!=1 or operations==[DIFF] and len(pairs)!=2:
        return INSUFFICIENT
    col=fields[0]
    raw=[r[col] for r in selected]
    if not all(re.fullmatch(r"[+-]?(?:\d{1,16}|\d{1,3}(?:,\d{3}){1,4})(?:\.\d{1,8})?",s) for s in raw):
        return INSUFFICIENT
    with localcontext() as ctx:
        ctx.prec=40
        nums=[Decimal(s.replace(',','')) for s in raw]
        value=sum(nums)
        label='合计'
        if operations==[DIFF]:
            value=abs(nums[0]-nums[1])
            label='相差'
        if operations==[AVG]:
            value/=len(nums)
            if value.as_tuple().exponent < -10:
                return INSUFFICIENT
            label='平均值为'
        lines.insert(0,col+label+_render(value)+'。')
    return '\n'.join(lines)


def _grams(s):
    return {x for x in terms(s) if len(x)>=2}


def missing_attribute(query,body):
    """Check the requested field, not just the document title or event name."""
    focus=re.split(r'[，,？?。；;、]',query.rstrip('？?。'))[-1]
    if not MARK.search(focus):
        return False
    labels=re.findall(r"品牌|厂商|型号|产地|国籍|专利|毕业|供应商|代理商|成立日期|预算|拨款|专线|邮编|电话|网址|单价|奖金|补助|保险金额",focus)
    if any(k not in body for k in labels):
        if not ('电话' in focus and re.search(r"\d{7,}",body) or
                '网址' in focus and re.search(r"https?://",body)):
            return True
    if re.search(r'多少钱|多少元|多少[万美]元|金额|售价|价格|费用',focus) and not re.search(r'元|￥|免费|免收|不收费|金额|售价|价格|费用',body):
        return True
    if re.search(r'哪一年|哪年|几几年',focus) and not re.search(r'\d{4}|[〇零一二三四五六七八九]{4}年',body):
        return True
    noun=re.search(r'([\w]{2,16}?)(?:是|为|有|叫|由)(?:多少|哪|什么|谁|何时)',focus)
    if noun:
        name=re.split(r'的|之后|以后|时|每月|是否',noun[1])[-1]
        if len(name)>=3 and not _grams(name[-5:])&_grams(body) and not re.search(SUM+'|'+AVG+'|'+DIFF,focus):
            return True
    return False


CHOICE=re.compile(r"选|满足|符合|可行|可用|适合|能否|哪家|可以|达标|能用|哪[一几]?[个项种些]能|的有哪些")
QUESTION=re.compile(r"有?哪[一几]?(?:家|个|项|些|款|处|种|位|边)|选谁|能用|可用")


def decide_pair(query,items):
    """Require explicit support for each conjunct. Unknown is not a negative."""
    if not CHOICE.search(query) or len(items)!=2:
        return None
    if re.search(r"不需要|不要|无需|不用|不带|不必|或者|任选|区别|比较|更|价格|便宜|至少|仅|超过|[0-9]|有无|禁止|不能|不允许|必须无",query):
        return None
    need=normalize(query)
    bodies=[]
    for s in items:
        need=need.replace(normalize(s['title']),"、")
        bodies.append(normalize(re.sub(r'^# .+?\n','',s['text'])).strip())
    need=QUESTION.sub("、",need)
    need=re.sub(r"共同要求|这两家|可供选择|必须|需要|想要|同时|支持|提供|允许|具备|要求|能否|可选|符合|满足|其中|之外|并且|而且|以及|可以|适合|应该|应当|包括","、",need)
    features=[s for s in re.split(r"[的能有可要是想都且并又与和及或选吗呢《》，、：；？?\s]+",need) if len(s)>=2]
    if not 2<=len(features)<=5 or any(len(s)>12 for s in features):
        return None
    eligible=[]
    unknown=False
    for i,body in enumerate(bodies):
        if conflict(need,body):
            continue
        if re.search("禁止|没有|不|未|暂停|仅限|另付|除外|部分|须|除非|无此|尚无|例外|停用|拒绝",body):
            return None
        if all(x in body for x in features):
            eligible.append(i)
        elif any(len(x)>=3 and not _grams(x)&_grams(body) for x in features):
            unknown=True
        else:
            return None
    if unknown:
        return INSUFFICIENT
    if not eligible:
        return None
    answer="两项都符合要求。" if len(eligible)==2 else f"只有《{items[eligible[0]]['title']}》符合要求。"
    for i,s in enumerate(items,1):
        quote=re.sub(r'^# .+?\n','',s["text"]).strip()
        answer+=f"\n《{s['title']}》{quote} [{i}]"
    return answer


def unproven(query,items):
    """Abstain when a requested feature is undocumented for a still-eligible option."""
    if not CHOICE.search(query):
        return False
    if re.search("更[快慢高低好大小长短贵轻重]|分别|各自|优劣|不需要|无需|不用|不必|或者|任选",query):
        return False
    q=normalize(query)
    for item in items:
        q=q.replace(normalize(item['title']),'，')
    bodies=[normalize(s["text"]) for s in items]
    skip=r"有哪些|哪一种|哪几家|哪一个|哪个|哪些|哪家|选哪|哪项|可以|可行|符合|满足|可选|可用|适合|能够|能否|要求|需要|必须|想要|同时|应该|应当|提供|支持|使用|允许|配有|包含|具备|安排|办理|要有|均可|是否|两家|两者|两项|方案|合适|条件|之一|以下|[和与且并或又能要有想可都选，、。？?；：中的是在及还《》\s]"
    parts=[p for p in re.split(skip,QUESTION.sub("、",q)) if len(p)>=2]
    for body in bodies:
        if conflict(q,body):
            continue
        for p in parts:
            if p in body or len(p)<2:
                continue
            known=_grams(p)&_grams(body)
            if len(p)>=4 and not _grams(p[-4:])&_grams(' '.join(bodies)):
                return True
            if not known and (len(p)>=3 or p in ''.join(bodies) and not re.search('不|禁止|拒|仅|只|限制|没有',body)):
                if any(t in p for t in ("周末","夜间","周六","周日","免费","过夜","工作日")):
                    continue
                return True
    return False


def section_score(q,line):
    if ARCHIVE.search(line) or line.startswith('#') or not 6<=len(line)<=400:
        return 0
    common=_grams(q)&_grams(line)
    if not common:
        return 0
    width=max((n for n in range(min(10,len(q)),1,-1)
               if any(q[i:i+n] in line for i in range(len(q)-n+1))),default=0)
    return len(common)+width


def locate_section(query,same):
    """Extract a unique operative statement. Keep citation numbers stable."""
    body='\n'.join(s['text'] for _,s in same)
    q=query.replace(same[0][1]['title'],'')
    if missing_attribute(q,body):
        return INSUFFICIENT
    if re.search('比较|对比|分别列|汇总|所有|全部|概括|总结|合计|多少种|为什么|是否|能否',q):
        return None
    candidates=[]
    for n,s in same:
        for line in s['text'].splitlines():
            line=line.strip()
            score=section_score(q,line)
            if score>=7:
                candidates.append((score,n,line))
    candidates.sort(reverse=True)
    if not candidates:
        return None
    best,n,line=candidates[0]
    if len(candidates)>1 and best<=candidates[1][0]+1:
        return None
    if missing_attribute(q,line):
        return INSUFFICIENT
    if len(MARK.findall(q))<=1 and not re.search(r"流程|处理|怎么|如何|步骤|规定|要求|办法|操作",q):
        tail=MARK.split(q.rstrip('？?'))[-1].strip('的呢啊了')
        if len(tail)>=2 and not _grams(tail)&_grams(line):
            return INSUFFICIENT
        if best<9:
            return None
    return f"{line} [{n}]"
