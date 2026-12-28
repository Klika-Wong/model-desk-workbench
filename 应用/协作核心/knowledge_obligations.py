"""Checks on independent requests within one named source. No corpus-specific vocabulary."""
import re
from decimal import Decimal, localcontext

# Match the value to its adjacent field, not to any number in a retrieved paragraph.
_SCALAR=re.compile(r'(?<![\d.±+\-负])(\d+(?:\.\d+)?)\s*([a-zA-Zμ°%]+|[\u4e00-\u9fff]{1,3}(?![\u4e00-\u9fff]))')
_BOUNDARY=re.compile(r'[。？！；，,、\n]|(?<=\D)\.(?!\d)')
_COMPARE=re.compile(r'相同吗|是否相同|一样吗|是否一样|相等吗|是否相等|相差|差多少|多出多少|合计|加起来|总和|谁更|哪个更|哪[个件份种项]更|哪[个件份种项]最')
_INTERROGATIVE=re.compile(r'多少|几(?!乎)|哪|何时|什么|谁|怎样|如何|怎么|有没有|是否|多久|多长|能否|可否|多大|为啥|[一-龥]不[一-龥]')
_SKIP=re.compile(r'分别|各自|具体|详细|确切|准确|实际|原文|材料|文中|文章|文档|资料|提到|记载|记录|标注|显示|指出|介绍|给出|提供|列出|请问|请把|告诉我|能不能|有没有|能否|可以|是否|这里|这个|那个|其中|它们|哪些|什么|怎么|如何|哪个|哪种|为何|多少|为什么|怎样|时候|什么样|一下|一个|一共|以及|还是|是不是|大约|大概|需要|要求|有无|确定|说明|写明|写在|文内|能够|支持|包括|没有')
_CHARS=re.compile('[一-龥A-Za-z0-9]+')

def _segments(text):
    return [s for s in re.split(r'[的了是在把从由和与及或对有能用为到得还要按将以其就才都又请吗呢啊中后时上里几哪谁]',_SKIP.sub(' ',text)) for s in _CHARS.findall(s) if len(s)>=2]

def _overlap(s,body):
    return any(s[i:i+2].casefold() in body.casefold() for i in range(len(s)-1))

def _value_pairs(q,text):
    """Use exact adjacent shared field spans. Ignore dates, ranges and list numbers."""
    pairs=set()
    for part in _BOUNDARY.split(text):
        part=re.sub(r'^\s*\d+[.)]\s*','',part)
        for m in _SCALAR.finditer(part):
            if re.search(r'\d\s*(?:至|到|[～~—-])\s*$',part[:m.start()]):continue
            prefix=re.sub(r'[\s是约为共达计各有()（*=:：]+$','',part[:m.start()])
            unit=m[2]
            if len(m[1])>20 or re.search(r'\d\s*[-~～—至到]\s*\d|[<>≤≥±]|\d,\d{3}',text) or re.match(r'[年月日时]',unit) or '约' in part or re.search(r'[以上下]|左右|余|多',part[m.end():m.end()+3]):continue
            for length in range(min(10,len(prefix)),0,-1):
                key=prefix[-length:]
                if not key.strip() or key not in q or not re.fullmatch(r'[一-龥A-Za-z]+',key):continue
                if len(key)==1 and not re.search(r'(?:^|[\s的按、和与比])'+key+r'(?:[和与是为、的各？?]|$|多少|相差|合计|更)',q):continue
                pairs.add((key,Decimal(m[1]),unit))
                break
    return pairs

def conclusion(q,groups):
    """Only infer for two unambiguous, explicitly requested scalars of identical units."""
    if not _COMPARE.search(q) or len(groups)>2:return ''
    pairs=[]
    for name,body in groups:
        values=_value_pairs(q,body)
        if len(values)!=(1 if len(groups)==2 else 2):return ''
        if len(groups)==1 and len({v[0]for v in values})!=2:return ''
        pairs.extend((name if len(groups)==2 else k,v,u,k)for k,v,u in sorted(values))
    if len(pairs)!=2:return ''
    (a,x,u,k),(b,y,w,l)=pairs
    if u!=w or (len(groups)==2 and k!=l):return ''
    with localcontext() as ctx:
        ctx.prec=48
        if re.search(r'合计|加起来|总和',q):return f'合计 {x+y}{u}。'
        if re.search(r'相差|差多少|多出多少',q):return f'相差 {abs(x-y)}{u}。'
    if re.search(r'相同|一样|相等',q):return '两者相同。' if x==y else '两者不同。'
    return ''

def missing(q,texts):
    """Look for an unsupported *focus*, not an unsupported word anywhere in the question."""
    body='\n'.join(texts)
    for c in re.split(r'[，,。；;？?！\n]',q):
        if not _INTERROGATIVE.search(c):continue
        raw=c
        c=_SKIP.sub(' ',c.replace('多少','№'))
        number=re.search('№|几(?!乎)',c)
        # Separate an object from the attribute being asked for. Keep compound nouns intact.
        field=re.split(r'[的是为\s]',c[:number.start()].rstrip(' 是为有') if number else c.rstrip(' 呢吗哪'))[-1]
        if number:
            suffix=c[number.end():].strip()
            if not re.search(r'\d|[一二两三四五六七八九十百千万零半]',body):return True
            if len(field)>=2 and re.search(r'的'+re.escape(field)+r'(?:是|为|有|具体|实际|约|\s)*(?:几|多少)',raw) and not _overlap(field,body):
                return True
            if len(field)>=3 and not _overlap(field,body) and not _overlap(suffix,body) and not (len(suffix)==1 and suffix in body):
                if re.search(r'(?:的|是|为)'+re.escape(field),c) or (len(field)>3 and not any(_overlap(k,body) for k in _segments(c))):return True
            if 3<=len(field)<=5 and field not in body and field[-2:] in body and field[:2] not in body:
                if not re.match(r'[用需放加做取有给按要]',field) and field[:-2] not in body:return True
            if suffix and suffix[0] in '个次台颗片块件本袋张条页份组层种位根批倍项名人套架只支':
                if not re.search(r'(?:[\d一二三四五六七八九十百两半]+)\s*'+suffix[0],body):return True
            if suffix and len(suffix)==2 and not _overlap(suffix,body) and not _overlap(field,body):
                if not re.fullmatch('毫升|千克|厘米|毫米|分钟|小时|公斤|秒钟',suffix):return True
        elif 3<=len(field)<=8 and re.search(r'有没有|是否|哪里|在哪|哪年|何时|哪天|哪位|何人|谁',raw):
            if not _overlap(field,body) and not re.search(r'如何|怎么|怎样|为什么',q):return True
    return False

def cover(q,options,ids):
    """Keep one value for each direct quantity request. Preserve ranking for open questions."""
    required=[]
    if re.search(r'几|多少|用量|多久|相同|相差|合计|各自',q):
        required.extend(n for n,item in enumerate(options) if _value_pairs(q,item[3]))
        for n,(_,_,_,t) in enumerate(options):
            for m in re.finditer(r'(?:几|多少)([一-龥])',q):
                if re.search(r'\d\s*'+m[1],t):required.append(n)
            for m in re.finditer(r'\d+(?:\.\d+)?\s*[a-zA-Z]+\s*([一-龥]{1,6})(?:\s|$)',t):
                if m[1] in q:required.append(n)
    for label in re.findall(r'([一-龥])不\1',q):
        for i,(_,_,_,t) in enumerate(options):
            if label in t and '不' in t and any(_overlap(k,t) for k in _segments(q)):required.append(i)
    return list(dict.fromkeys(required+list(ids)))[:5]
