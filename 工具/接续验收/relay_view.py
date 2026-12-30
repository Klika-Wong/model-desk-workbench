"""Text-only view of a synthetic receipt. No side effects or client discovery."""
from dataclasses import dataclass
import unicodedata

from relay_fixtures import ALPHA, BETA

PAUSED = {
    "pending": "待核对。请先确认上一轮的完成回执。",
    "withheld": "内容已隐藏。请到来源端核对共享范围。",
    "truncated": "内容已截断。请到来源端核对完整回复。",
    "offline": "来源离线。请恢复连接并核对上一轮状态。",
    "unknown": "结果未知。请核对原回执，避免重复执行。",
}


def normalized(text):
    return " ".join(text.casefold().split())


def intent(anchor):
    if not isinstance(anchor, str):
        raise ValueError("invalid anchor")
    text = normalized(anchor)
    if text in ("继续", "接着聊", "continue", "beginning"):
        return "resume", ""
    if text in ("哪些对话中断了", "list interrupted"):
        return "list", ""
    for prefix in ("继续", "resume "):
        if text.startswith(prefix):
            title = text[len(prefix):].strip()
            if title.startswith("〈") and title.endswith("〉"):
                title = title[1:-1].strip()
            if title:
                return "resume", title
    raise ValueError("unsupported anchor")


@dataclass(frozen=True)
class Task:
    title: str
    workspace: str
    source: str
    alias: str = ""

    @property
    def label(self):
        return f"{self.title} · {self.workspace} · {self.source}"

    def matches(self, title):
        return not title or title in (normalized(self.title), normalized(self.alias))

    def metadata(self):
        return dict(title=self.title, workspace=self.workspace, source=self.source)


PINE = Task(**ALPHA, alias="Day Plan")
BIRCH = Task(**BETA, alias="Day Plan")
STOPPED = Task("午后核对", "青松", "WorkBuddy", "Review")


@dataclass(frozen=True)
class Panel:
    text: str
    current: Task | None = None
    choices: tuple[Task, ...] = ()

    def select(self, number, granted):
        if type(number) is not int or not 1 <= number <= len(self.choices):
            raise ValueError("invalid selection")
        task = self.choices[number - 1]
        if task not in granted:
            raise PermissionError("no longer shared")
        return task


def present(anchor, result, granted):
    action, title = intent(anchor)
    if not isinstance(result, dict) or not isinstance(result.get("state"), str):
        raise ValueError("invalid receipt")
    state = result["state"]
    if state == "none" and len(result) == 1:
        return Panel("没有匹配的共享对话。请核对名称或在来源端确认共享。")
    if (state in PAUSED and result == dict(state=state, question=None, answer=None, requires_confirmation=True)
            and result["requires_confirmation"] is True):
        return Panel(PAUSED[state])

    permitted = [t for t in granted if t.matches(title)]

    def identify(metadata):
        matches = [t for t in permitted if metadata == t.metadata()]
        if len(matches) != 1:
            raise ValueError("invalid or ambiguous target")
        return matches[0]

    if (state == "ready" and action == "resume"
            and set(result) == {"state", "target", "answer", "requires_confirmation"}
            and result["requires_confirmation"] is False):
        task = identify(result["target"])
        answer = result["answer"]
        if len(permitted) != 1 or not isinstance(answer, str) or not answer.strip():
            raise ValueError("cannot confirm unique result")
        return Panel(f"已定位演练任务 {task.label}\n上一轮公开回复为「{answer}」", current=task)
    expected = "interrupted" if action == "list" else "ambiguous"
    if state == expected and set(result) == {"state", "candidates"} and isinstance(result["candidates"], list):
        tasks = tuple(map(identify, result["candidates"]))
        if len(set(tasks)) == len(tasks) and len(tasks) >= (1 if action == "list" else 2):
            heading = "中断的对话，请先核对。" if action == "list" else "请选择对话编号。"
            lines = [f"{i}. {t.label}" for i, t in enumerate(tasks, 1)]
            return Panel("\n".join([heading] + lines), choices=tasks)
    raise ValueError("malformed receipt")


def sidebar(granted, current):
    groups = {}
    for task in dict.fromkeys(granted):
        marker = "▶" if task == current else " "
        groups.setdefault(task.workspace, []).append(f"{marker} {task.title} · {task.source}")
    return groups


def cell_width(char):
    return 2 if unicodedata.east_asian_width(char) in "WF" else 1


def narrow_lines(text, columns):
    """Approximate Chinese monospace wrapping for these fixtures only."""
    if columns < 2:
        raise ValueError("insufficient width")
    for line in text.splitlines():
        row, used = "", 0
        for char in line:
            size = cell_width(char)
            if used + size > columns:
                yield row
                row, used = "", 0
            row += char
            used += size
        yield row
