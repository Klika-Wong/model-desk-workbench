"""Bound optional context locally. No extra model, cache or background sampler."""
import hashlib
import json
import re
from statistics import median


def memory_budget(body, question="", usage=None, remaining_chars=None):
    if remaining_chars is not None and (type(remaining_chars) is not int or remaining_chars < 0):
        raise ValueError("剩余可用字符须为非负整数")
    used, size = (usage or {}).get("used"), (usage or {}).get("size")
    pressure = type(used) is int and type(size) is int and size > 0 and used * 5 >= size * 4
    length = len(question) + len(body.get("goal") or "")
    count = len(body.get("files") or []) + len(body.get("acceptance") or [])
    if pressure or length > 4000:
        budget = 240
    elif count >= 6 or length >= 600:
        budget = 1200
    elif count >= 3 or length >= 100:
        budget = 600
    else:
        budget = 240
    return budget if remaining_chars is None else min(budget, remaining_chars // 4)


# Keep whole lines and their relative order. When salient lines cannot fit,
# prefer the original over a potentially misleading partial constraint.
IMPORTANT = re.compile(
    r"目标|决定|决策|证据|验收|风险|阻塞|待办|下一步|不得|不要|禁止|务必|必须|不能|请勿|仅限|失败|未完成|"
    r"\b(goal|decision|evidence|acceptance|risk|block|blocked|blocker|next|todo|must|never|not|failed)\b", re.I)


def compact_handoff(record, task, limit=600):
    text = record.get("summary", "")
    if len(text) <= limit:
        return record
    lines = text.strip().splitlines()
    if len(lines) == 1:
        lines = re.split(r"(?<=[。！？])|(?<=[.!?])\s+", text.strip())
    selected = {i for i, line in enumerate(lines) if IMPORTANT.search(line)}
    selected.update((0, len(lines)-1))
    # A section heading on its own needs its contents as well.
    for i in sorted(selected):
        if lines[i].rstrip().endswith((":", "：")):
            return record
    def excerpt(indices):
        parts = []
        last = -1
        for i in sorted(indices):
            if i > last + 1:
                parts.append("…")
            parts.append(lines[i])
            last = i
        return "\n".join(parts)
    # Keep neighboring qualifications where possible. For a long unstructured
    # passage, the beginning and end alone are insufficient evidence.
    if not any(IMPORTANT.search(lines[i]) for i in selected):
        return record
    nearby = selected | {i+d for i in selected for d in (-1,1) if 0 <= i+d < len(lines)}
    short = excerpt(nearby)
    if len(short) > limit:
        short = excerpt(selected)
    if len(short) > limit or len(short) + 140 >= len(text):
        return record
    return dict(record, summary=short, truncated=True, original_chars=len(text),
                full=f"workbench_task_handoff(task_id={json.dumps(task)})")


class TaskBlocks(dict):
    def __init__(self, body, mode, usage):
        if mode not in ("auto", "full", "light", "no_memory"):
            raise ValueError("无效的上下文模式")
        super().__init__()
        self.body, self.mode, self.usage = body, mode, usage

    def prepare(self, task, question, encode, previous):
        budget = {"light":240, "full":1200, "no_memory":0}.get(self.mode)
        if budget is None:
            budget = memory_budget(self.body, question, self.usage)
        # Hash bounded source blocks separately. On a completed same-session hit
        # the original receipt already contains the hashes of the adapted blocks.
        key = hashlib.sha256()
        for name, value in self.items():
            if name == "progress":
                continue  # Peer activity changes independently of memory and handoff.
            key.update(hashlib.sha256(name.encode()).digest())
            key.update(hashlib.sha256(value.encode()).digest())
        progress = len(encode(self["progress"]).encode())
        metrics = dict(mode=self.mode, budget=budget, source=key.hexdigest(), progress_bytes=progress)
        # A short follow-up need not resend a smaller version of an already
        # delivered preview. Explicit choices and real pressure still win.
        if (previous and self.mode == previous.get("mode") == "auto"
                and metrics["source"] == previous.get("source")
                and previous.get("budget") in (240,600,1200)
                and len(question) < 100 and not self.usage):
            metrics["budget"] = budget = max(budget, previous["budget"])
        if (previous and all(previous.get(k) == metrics[k] for k in ("mode","budget","source"))
                and type(previous.get("reference_bytes")) is int and type(previous.get("progress_bytes")) is int):
            reference = previous["reference_bytes"] + progress - previous["progress_bytes"]
            return None, dict(metrics, reference_bytes=reference, shortened=False)
        result = self.copy()
        shortened = False
        if self.mode != "full" and "handoff" in self:
            full = json.loads(self["handoff"])
            limit = 360 if self.mode == "light" else 900 if budget == 1200 else 600
            preview = compact_handoff(full, task, limit)
            if preview is not full:
                result["handoff"] = encode(preview)
                shortened = True
        if budget < 1200:
            pins = [(k, json.loads(v)) for k,v in self.items() if k.startswith("memory/")]
            pins.sort(key=lambda pair: len(pair[1]["body"]))
            left = budget
            for i,(key,item) in enumerate(pins):
                size = left // (len(pins)-i)
                if len(item["body"]) > size:
                    item.update(body=item["body"][:size], truncated=True)
                    result[key] = encode(item)
                left -= len(item["body"])
        return result, dict(metrics, shortened=shortened)


def context_stats(store, task, host):
    """Same bounded window as the conversation, without question or answer bodies."""
    with store.connect() as db:
        db.execute("ATTACH DATABASE ? AS calls", (str(store.ledger.exchange.database),))
        rows = db.execute("""SELECT t.context_metrics, t.first_ms,
            json_extract(json_patch(t.usage,coalesce(s.usage,'{}')),'$.input_tokens') AS tokens
            FROM (SELECT id,status,context_metrics,first_ms,usage,seq FROM task_dialogue_turns
                WHERE task=? AND host=? AND role='chat' ORDER BY seq DESC LIMIT 60) t
            LEFT JOIN calls.native_usage_supplements s ON s.call_id='dialog-' || t.id
            WHERE t.status='completed' AND t.context_metrics IS NOT NULL ORDER BY t.seq DESC""",
            (task, host)).fetchall()
    result = dict(rounds=0, reference_bytes=0, sent_bytes=0, reused=0, shortened=0,
                  last_budget=0, input_tokens=0, reported=0, first_ms=None, timed=0)
    times = []
    for row in rows:
        try:
            metrics = json.loads(row["context_metrics"])
            values = {k:int(metrics[k]) for k in ("reference_bytes","sent_bytes","reused","shortened","budget")}
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if not result["rounds"]:
            result["last_budget"] = values["budget"]
        for key in ("reference_bytes","sent_bytes","reused","shortened"):
            result[key] += values[key]
        result["rounds"] += 1
        if type(row["tokens"]) is int and row["tokens"] >= 0:
            result["input_tokens"] += row["tokens"]
            result["reported"] += 1
        if type(row["first_ms"]) is int and row["first_ms"] >= 0:
            times.append(row["first_ms"])
    if times:
        result.update(first_ms=median(times), timed=len(times))
    return result
