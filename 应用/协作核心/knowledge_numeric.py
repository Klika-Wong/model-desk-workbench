"""A conservative fast path for explicit, single-value integer configuration questions."""
import json
import re

from knowledge_answers import INSUFFICIENT
from knowledge_rank import identifiers


ALIASES = {"位": "人", "名": "人", "条": "行", "字符": "字", "百分数": "%",
           "百分比": "%", "回": "次", "遍": "次", "日": "天", "钟头": "小时"}
UNITS = set("毫秒 秒 分钟 小时 工作日 天 年 GiB MiB KiB Mbps DPI 像素 页 份 轮 台 笔 件 核 张 块 层 封 米 千米 千克 帧 点 字节".split())
UNIT = re.compile("|".join(sorted(UNITS | set(ALIASES) | set(ALIASES.values()),
                                  key=lambda word: (-len(word), word))), re.I)
INTEGER = re.compile(r"(?<![\w.+-])[0-9]{1,12}(?![\w.])", re.ASCII)
COMPLEX = re.compile(r"为什么|怎么|怎样|说明|解释|哪些|如果|如何|对比|分别|差|比较|合计|总共|以及|同时|换算|计算|平均|原因|影响|[和与及、/]|[，,。；;].*(?:几|多少)|[？?].+\S")
QUANTITY = re.compile(r"(?:取值为|等于)?(?:多少|几个?)|取值为|等于")


def _unit(text):
    match = UNIT.match(text.lstrip())
    return ALIASES.get(match[0], match[0].casefold()) if match else None


def select_number(model, query, sources, generate):
    """Return None for general, ambiguous, compound or non-integer requests."""
    if model.split(":")[0] != "ds7b-fast" or COMPLEX.search(query):
        return None
    markers = list(QUANTITY.finditer(query))
    if len(markers) != 1 or not sources:
        return None
    keys = identifiers(query)
    first = sources[0]
    title = first["title"]
    text = first["text"]
    if len(keys) == 1:
        if not keys.issubset(identifiers(text)):
            return None if any(keys.issubset(identifiers(s["text"])) for s in sources) else INSUFFICIENT
        if any(keys.issubset(identifiers(s["text"])) for s in sources[1:]):
            return None
    elif keys or len(title) < 3 or title not in query:
        return None
    body = text.partition("\n")[2] if text.startswith("# ") else text
    # Decimal, signed and range values need their original wording and units.
    if re.search(r"\d[.,:/~～至-]\d|[+−-]\d|[一二三四五六七八九十百千万]分之", body):
        return None
    requested = _unit(query[markers[0].end():])
    matches = list(INTEGER.finditer(body))
    if not 1 <= len(matches) <= 8:
        return None
    options = {}
    for match in matches:
        unit = UNIT.match(body[match.end():].lstrip())
        if requested and unit and _unit(unit[0]) != requested:
            continue
        value = match[0] + (unit[0] if unit else "")
        options[value] = value
    if not options:
        return None
    choices = {chr(65+i): value for i,value in enumerate(options.values())}
    choices["X"] = "未提及"
    prompt = text + "\n问题：" + query + "\n" + "  ".join(f"{k}. {v}" for k,v in choices.items())
    schema = {"type":"object", "properties":{"choice":{"type":"string","enum":list(choices)}},
              "required":["choice"],"additionalProperties":False}
    reply = generate("generate", dict(model=model, system="依据资料选择回答所问属性的选项。未明确提及选 X。",
                     prompt=prompt, format=schema, stream=False, think=False,
                     options=dict(temperature=0, num_predict=48, seed=1226)))
    if reply.get("done_reason") == "length":
        raise ValueError("回答被截断")
    result = json.loads(reply["response"])
    if not isinstance(result, dict) or result.get("choice") not in choices:
        raise ValueError("无有效选项")
    key = result["choice"]
    return INSUFFICIENT if key == "X" else choices[key] + " [1]"
