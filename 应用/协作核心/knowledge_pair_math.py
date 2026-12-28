"""Compute simple relations only for two distinct, uniquely labelled exact readings."""
import re
import unicodedata
from decimal import Decimal, localcontext

_PAIR = re.compile(
    r'(?P<key>[\u3400-\u9fffA-Za-z0-9_]{2,30}?)'
    r'(?:\s*(?:是|为|可达|达到|有|=|:)\s*|\s*)'
    r'(?P<value>[0-9]+(?:\.[0-9]+)?)\s*(?P<unit>[a-zA-Zμ°%\u3400-\u9fff]{1,6})$')
_LIMIT = re.compile(r'约|至少|至多|大于|小于|超过|以上|以下|大概|[±<>≤≥~—～－]|[0-9]-[0-9]|负[0-9]')


def _readings(query, excerpts):
    hits = {}
    for text in excerpts:
        s = unicodedata.normalize('NFKC',text)
        if re.search(r'\d,\d{3}',s):
            continue
        for clause in re.split(r'[,。;、\n()]+',s):
            clause = clause.strip().lstrip('-* ')
            if not clause or _LIMIT.search(clause):
                continue
            match = _PAIR.fullmatch(clause)
            if not match or len(match['value'])>18:
                continue
            key = match['key']
            # Never silently shorten a field name to another, e.g. total to subtotal.
            if key not in query and '的' in key:
                key=key.rsplit('的',1)[1]
            if len(key)<2 or key not in query or key.isnumeric() or query.count(key)!=1:
                continue
            hits.setdefault(key,set()).add((Decimal(match['value']),match['unit']))
    return hits


def compute_relation(query, excerpts):
    """Return a conclusion only. Existing citation-bearing excerpts stay alongside it."""
    q = unicodedata.normalize('NFKC',query)
    if not re.search(r'几倍|多少倍|比.+(?:多|少)(?:几|多少)|相差多少',q):
        return ''
    hits=_readings(q,excerpts)
    if len(hits)!=2 or any(len(v)!=1 for v in hits.values()):
        return ''
    a,b=sorted(hits,key=q.index)
    if a in b or b in a:
        return ''
    (x,u), (y,v) = (next(iter(hits[k])) for k in (a,b))
    if u!=v or u=='%':
        return ''
    middle=q[q.index(a)+len(a):q.index(b)]
    tail=q[q.index(b)+len(b):]
    with localcontext() as ctx:
        ctx.prec=48
        if re.search('几倍|多少倍',tail):
            if re.search(r'后者是前者',tail):
                a,b,x,y=b,a,y,x
            elif not (re.search(r'前者是后者',tail) or middle.strip() in ('是','为')):
                return ''
            if y==0 or x%y!=0:
                return ''
            return f'{a}是{b}的{int(x/y)}倍。'
        if middle.strip()=='比':
            if not re.match(r'(多|少)(几|多少)',tail):
                return ''
            if x==y:
                return f'两项相等，均为{x}{u}。'
            return f'{a}比{b}{"多" if x>y else "少"}{abs(x-y)}{u}。'
        if '相差多少' in tail:
            return f'两项相差{abs(x-y)}{u}。'
    return ''
