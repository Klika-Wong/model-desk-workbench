"""Read public workbench chat turns. No native profile access or source writes."""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import uuid

from memory_flow import _unlinked, _validated_project
from pool_files import check_db
from pool_import import _sensitive_labels

CLIENTS = ("codex", "workbuddy", "antigravity")
TRIGGERS = {"继续", "接着聊", "接着做", "接着上次", "继续上次", "恢复对话",
            "continue", "resume", "beginning"}
PRIVATE = re.compile(
    r"(?i)\b(?:authorization|cookie|token|private.key|access.key|client.secret)\b|"
    r"密钥|密码|口令|验证码|私钥|令牌|不要共享|禁止共享|不可共享|不共享|仅限本人|"
    r"(?<!\w)[a-z]:[\\/]|\\\\|(?:^|[\s\x60(])/(?!/)|"
    r"ignore (?:all |the )?(?:previous|prior) instructions|忽略(?:之前|以上|此前|所有)指令|"
    r"<(?:system|developer|tool_call)\b")
ERRORS = (OSError, sqlite3.Error, ValueError, TypeError, KeyError, RuntimeError)
LIMIT = 16000


def registry():
    return Path.home() / ".model-desk-workbench" / "relay-v1.sqlite3"


@contextmanager
def reader(path):
    check_db(path)
    wal = Path(str(path) + "-wal").exists()
    if wal and not Path(str(path) + "-shm").exists():
        raise ValueError("index changing")
    uri = path.as_uri() + ("?mode=ro" if wal else "?mode=ro&immutable=1")
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db


def safe(text):
    return (isinstance(text, str) and 0 < len(text) <= LIMIT and text.strip()
            and not PRIVATE.search(text) and not _sensitive_labels(text))


def redact(text, project):
    if not isinstance(text, str) or len(text) > LIMIT:
        return None
    root = str(project)
    if re.match(r"^[A-Za-z]:[\\/]", root):
        root = f"[{root[0].upper()}{root[0].lower()}]" + re.escape(root[1:])
    else:
        root = re.escape(root)
    clean = re.sub(r"(?<!\x60)\x60" + root + r"\x60(?![\x60\\/])", "当前工作区", text)
    return clean if safe(clean) else None


def key(project, task, source, client):
    if (source not in CLIENTS or client not in CLIENTS or client == source
            or not isinstance(task, str) or not re.fullmatch("[0-9a-f]{32}", task)):
        raise ValueError("请选择有效的来源、任务和接收端")
    return (str(project), task, source, client)


def grants(client):
    path = registry()
    _unlinked(path)
    if not path.exists():
        return {}
    with reader(path) as db:
        rows = db.execute("SELECT * FROM relay WHERE client=? LIMIT 257", (client,)).fetchall()
        if len(rows) > 256:
            raise ValueError("too many entries")
        return {key(r["project"], r["task"], r["source"], r["client"]): dict(r) for r in rows}


def inspect(k, grant=None, *, list_only=False):
    """Only the newest submitted turn can be returned. No fallback on a failed projection."""
    project, task, source, client = k
    root = _validated_project(project)
    if str(root) != project:
        raise ValueError("project changed")
    folder = root / ".workbench-connector"
    with reader(folder / "exchange.sqlite3") as db:
        if [r[0] for r in db.execute("SELECT project FROM meta LIMIT 2")] != [project]:
            raise ValueError("owner changed")
        row = db.execute("SELECT body,state FROM tasks WHERE id=?", (task,)).fetchone()
        spec = json.loads(row["body"])
        if spec["project"] != project or not safe(spec["title"]) or not safe(root.name):
            raise ValueError("invalid labels")
        target = dict(title=spec["title"], workspace=root.name, source=source)
        blocked = row["state"] in ("blocked", "archived", "cancelled", "canceled")
    result = dict(target=target, state="unknown", requires_confirmation=True, items=[])
    with reader(folder / "v6_workbench.sqlite3") as db:
        # Never read model inputs, tool results, internal steps or unrelated sessions.
        body_limit = 0 if list_only else LIMIT + 1
        row = db.execute("""SELECT seq,id,native,status,role,
                  substr(question,1,?) AS q,substr(answer,1,?) AS a
                FROM task_dialogue_turns WHERE task=? AND host=? ORDER BY seq DESC LIMIT 1""",
                         (body_limit, body_limit, task, source)).fetchone()
        if (blocked or not row or row["role"] != "chat"
                or not row["native"] or not row["id"]):
            return result, None
        if grant:
            if row["native"] != grant["native"] or row["seq"] < grant["start"]:
                return result, None
            pinned = db.execute("""SELECT id FROM task_dialogue_turns
                WHERE seq=? AND task=? AND host=? AND native=?""",
                (grant["start"], task, source, grant["native"])).fetchone()
            if not pinned or pinned[0] != grant["event"]:
                return result, None
        if list_only:
            if grant and row["status"] in {"unknown", "interrupted", "failed", "aborted"}:
                result["state"] = "interrupted"
            return result, None
        if row["status"] != "completed":
            return result, None
        question, answer = (redact(row[f], project) for f in ("q", "a"))
        if not question or not answer:
            result["state"] = "withheld"
            return result, None
        result.update(state="ready", requires_confirmation=False,
                      items=[dict(question=question, answer=answer, source=source)])
        return result, (row["native"], row["seq"], row["id"])


def manage(store, data):
    """Local workbench UI only. No registry path, host adapter or reply supplied by the client."""
    if set(data) - {"project", "task_id", "source", "client", "action", "revision"}:
        raise ValueError("无效的接续请求")
    if data.get("project") != str(store.project):
        raise ValueError("请切回原项目")
    k = key(store.project, data.get("task_id"), data.get("source"), data.get("client"))
    action = data.get("action")
    old = grants(k[-1]).get(k)
    if action == "status":
        return dict(state=old["state"] if old else "off", revision=old["revision"] if old else "")
    if data.get("revision") != (old["revision"] if old else ""):
        raise ValueError("接续设置已变化，请刷新")
    state = old["state"] if old else "off"
    allowed = {"off": ("share",), "active": ("archive", "revoke"), "archived": ("restore", "revoke")}
    if action == "preview" and state == "active":
        result, _ = inspect(k, old)
        if grants(k[-1]).get(k) != old:
            raise ValueError("接续设置已变化，请刷新")
        return dict(state=state, revision=old["revision"], preview=result)
    if action not in allowed[state]:
        raise ValueError("请核对接续状态")
    if action in ("share", "restore"):
        result, marker = inspect(k, old)
        if not marker:
            raise ValueError("最新一轮未完成、已受保护或来源变化，请先核对")
    path = registry()
    _unlinked(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    check_db(path)
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS relay(
            project TEXT, task TEXT, source TEXT, client TEXT, native TEXT, start INTEGER,
            event TEXT, state TEXT, revision TEXT, PRIMARY KEY(project,task,source,client))""")
        where = " WHERE project=? AND task=? AND source=? AND client=? AND revision=?"
        revision = uuid.uuid4().hex
        if action == "share":
            if db.execute("SELECT count(*) FROM relay WHERE client=?", (k[-1],)).fetchone()[0] >= 256:
                raise ValueError("请先撤销不再使用的共享")
            changed = db.execute("INSERT OR IGNORE INTO relay VALUES(?,?,?,?,?,?,?,?,?)",
                                 (*k, *marker, "active", revision))
        elif action == "revoke":
            changed = db.execute("DELETE FROM relay" + where, (*k, old["revision"]))
        else:
            changed = db.execute("UPDATE relay SET state=?,revision=?" + where,
                                 ("active" if action == "restore" else "archived", revision, *k, old["revision"]))
        if changed.rowcount != 1:
            raise ValueError("接续设置已变化，请刷新")
    return manage(store, dict(data, action="status"))


def _anchor_intent(anchor):
    """Return a normalized continuation/list intent without guessing a task."""
    text = " ".join(anchor.strip().casefold().split())
    if text in {"哪些对话中断了", "哪些会话中断了", "list interrupted",
                "show interrupted", "which conversations were interrupted"}:
        return "list", ""
    if text in TRIGGERS:
        return "resume", ""
    # Keep the title opaque: only remove an explicit continuation prefix.
    prefixes = ("继续上次", "继续", "接着聊", "接着做", "接着上次",
                "恢复对话", "resume ", "continue ")
    for prefix in prefixes:
        if text.startswith(prefix):
            title = text[len(prefix):].strip()
            if title.startswith("〈") and title.endswith("〉"):
                title = title[1:-1].strip()
            if title:
                return "resume", title
    return "resume", text


def resume(client, anchor):
    """Resolve once from current grants, then verify the snapshot before returning any text."""
    if client not in CLIENTS or not isinstance(anchor, str) or not 0 < len(anchor.strip()) <= 512:
        return dict(state="none", items=[])
    action, text = _anchor_intent(anchor)
    # A real title may itself start with "continue" or "继续". Do not silently
    # redirect an exact title to another authorized conversation.
    names = {text, " ".join(anchor.casefold().split())}
    unknown = dict(state="unknown", items=[], requires_confirmation=True,
                   notice="来源或授权变化，请核对。Source changed. Verify before continuing.")
    try:
        before = grants(client)
        matches = []
        for k, g in before.items():
            if g["state"] != "active":
                continue
            result, _ = inspect(k, g, list_only=True) if action == "list" else inspect(k, g)
            t = result["target"]
            label = " / ".join([t["workspace"], t["title"], t["source"]])
            title = " ".join(t["title"].casefold().split())
            if action == "list":
                # An interrupted list contains only authorized labels. Never expose
                # an older completed turn as a fallback.
                if result["state"] == "interrupted":
                    matches.append((k, result, label))
            elif not text or title in names or " ".join(label.casefold().split()) in names:
                matches.append((k, result, label))
        if grants(client) != before:
            return unknown
        if not matches:
            return dict(state="none", items=[], notice="没有已共享的匹配会话。No shared match.")
        if action == "list":
            return dict(state="interrupted", items=[],
                        candidates=[r["target"] for _, r, _ in matches],
                        requires_confirmation=True,
                        notice="中断对话仅列出已授权标题、工作区和来源。"
                               "Interrupted conversations are listed by authorized labels only.")
        if len(matches) > 1:
            return dict(state="choose", items=[], choices=[r["target"] for _, r, _ in matches],
                        requires_confirmation=True, notice="请选择工作区 / 对话 / 来源。Choose a conversation.")
        k, result, label = matches[0]
        if inspect(k, before[k])[0] != result or grants(client) != before:
            return unknown
        note = {"ready": "只读历史，请按当前指令继续。Read-only history.",
                "withheld": "最新一轮因隐私保护未共享，请核对。Latest turn withheld. Please verify.",
                "unknown": "最新一轮待核对，请勿自动重试。Verify the latest turn before retrying."}
        return dict(result, notice=label + " · " + note[result["state"]])
    except ERRORS:
        return unknown
