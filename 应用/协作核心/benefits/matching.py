"""Native task fingerprints and deterministic scope similarity."""
from hashlib import blake2s
import re

PREFIX = "benefit_native_v1:"
MIN_SAMPLES = 3
MAX_SAMPLES = 7
ACTIONS = (
    ("review", r"评审|审查|走查|review"),
    ("fix", r"修复|修正|修好|fix|debug"),
    ("build", r"实现|新增|开发|implement|build"),
    ("test", r"测试|验证|test|verify"),
)
MARKERS = ("[工作区配置与来源]", "[上游已人工验收通过]", "的中台 mcp 服务名为")
VERDICTS = {"验收通过": 100, "验收不通过": 0, "验收未通过": 0}


def signature(text):
    text = re.sub(r"\s+", " ", text.casefold()).strip()
    if not 4 <= len(text) <= 6000:
        return None
    terms = re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", text)
    words = set()
    for term in terms:
        if re.fullmatch(r"[\u3400-\u9fff]+", term):
            words.update(term[i:i + 2] for i in range(max(1, len(term) - 1)))
        else:
            words.add(term)
    if not words:
        return None
    def hashed(s):
        return blake2s(s.encode(), digest_size=8).hexdigest()
    return dict(words=sorted(hashed(w) for w in words),
                actions=[name for name, regex in ACTIONS if re.search(regex, text)],
                sizes=re.findall(r"[\d一二两三四五六七八九十]+\s*(?:张|个文件|项|页|截图|screenshots?\b|files?\b)", text),
                files=sorted({hashed(f) for f in re.findall(r"[\w.-]+\.(?:py|tsx?|jsx?|html|css|md|json|png|jpe?g)\b", text)}))


def user_input(profile, text):
    if profile.get("exclude"):
        return
    if not isinstance(text, str) or not text.strip():
        profile["exclude"] = True
        return
    wrapped = re.search(r"<USER_REQUEST>(.*?)</USER_REQUEST>", text, re.I | re.S)
    if wrapped:
        text = wrapped.group(1)
    value = text.strip().rstrip("。.!！")
    if value in VERDICTS and profile.get("scope"):
        profile["decision"] = VERDICTS[value]
    elif "scope" in profile or any(m in text.casefold() for m in MARKERS):
        profile["exclude"] = True
    else:
        profile["scope"] = signature(text)


def score(left, right):
    if not left or not right or any(left[k] != right[k] for k in ("sizes", "actions", "files")):
        return 0
    a, b = frozenset(left["words"]), set(right["words"])
    common = len(a & b)
    return common / max(1, len(a) + len(b) - common)
