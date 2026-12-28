"""A low-overlap safeguard for ds7b-fast Chinese prose, not a factuality judge."""
import re
from decimal import Decimal, localcontext
from knowledge_answers import UNCITED, INSUFFICIENT
from knowledge_rank import terms


def _pairs(text):
    return {t for t in terms(text) if len(t) == 2 and not t.isascii()}


def check_support(query, answer, evidence):
    if answer in (UNCITED, INSUFFICIENT):
        return answer
    if not supported_arithmetic(query,answer,evidence):
        return INSUFFICIENT
    # Short answers, code, numbers and non-Chinese text have too little signal.
    novel = _pairs(answer) - _pairs(query)
    if len(novel) < 6:
        return answer
    refs = {int(n) for n in re.findall(r"\[(\d+)\]", answer)}
    original = "\n".join(s["text"] + "\n" + s["title"]
                         for i, s in enumerate(evidence, 1) if i in refs)
    if 5 * len(novel & _pairs(original)) < len(novel):
        return "现有资料无法核实回答，请查看以下原文。"
    return answer


# Check the common two-source, explicit scalar case only. A citation index,
# a number in the question, or a second value from source A cannot supply B.
_OPERATION = re.compile(r'相差|差多少|差值|合计|加起来|总和|之和')
_MAGNITUDE = re.compile(r'\d+(?:\.\d+)?')
_LITERAL = re.compile(r'(?<![\d.负+\-±])(\d+(?:\.\d+)?)\s*([a-zA-Zμ°％%]+|[一-龥]{1,4})(?=$|[\s，、：。；,.!！?？;）)])')


def supported_arithmetic(query, answer, evidence):
    if not _OPERATION.search(query):
        return True
    refs = sorted({int(i) for i in re.findall(r'\[(\d+)\]', answer)})
    if len(refs) < 2:
        return True
    plain = re.sub(r'\[\d+\]', '', answer)
    op = _OPERATION.search(plain)
    if not _MAGNITUDE.search(plain):
        return True
    if (len(refs) != 2 or not op or refs[0] < 1 or refs[-1] > len(evidence)
            or re.search(r'约|大概|范围|左右|[±≈<>≤≥]', plain)):
        return False
    # Require two explicit quantities before the operation and a single result after.
    lhs, rhs = plain[:op.start()], plain[op.end():]
    terms = _LITERAL.findall(lhs)
    result = _LITERAL.findall(rhs)
    if len(terms) != 2 or len(result) != 1 or len(_MAGNITUDE.findall(plain)) != 3:
        return False
    (a,u),(b,v) = terms
    c,w = result[0]
    if u != v or u != w or max(map(len,(a,b,c))) > 20:
        return False
    sources = [evidence[i-1] for i in refs]
    if sources[0].get('path') and sources[0].get('path') == sources[1].get('path'):
        return False

    def witnessed(value, src):
        # Match the decimal and its unit as a pair. Do not use a range endpoint.
        pattern = r'(?<![\d.负+\-±])' + re.escape(value) + r'\s*' + re.escape(u) + r'(?![a-zA-Z/])'
        for m in re.finditer(pattern, src['text']):
            if not re.search(r'(?:[约近至到~～—\-±]|至少|至多)\s*$',src['text'][:m.start()]):
                return True
        return False

    def binds(i,j):
        names = [sources[k].get('title','') for k in (i,j)]
        if all(names) and all(name in lhs for name in names) and lhs.index(names[0]) > lhs.index(names[1]):
            return False
        return witnessed(a,sources[i]) and witnessed(b,sources[j])

    if not (binds(0,1) or binds(1,0)):
        return False
    with localcontext() as ctx:
        ctx.prec = 48
        delta = bool(re.search('相差|差多少|差值',query))
        if delta != bool(re.search('相差|差多少|差值',op[0])):
            return False
        expected = abs(Decimal(a)-Decimal(b)) if delta else Decimal(a)+Decimal(b)
        return expected == Decimal(c)
