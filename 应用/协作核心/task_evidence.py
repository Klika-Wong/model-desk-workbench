"""Version-bound task findings. Never store the document, search query or private agent context."""
import hashlib
import json


def _key(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _available(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_windows'").fetchone()


def remember_window(db, task, read_id, reader, result):
    db.execute("""CREATE TABLE IF NOT EXISTS task_windows(
        read_id TEXT PRIMARY KEY, task TEXT, revision TEXT, owner TEXT, author TEXT,
        start INTEGER, end INTEGER, line INTEGER, last_line INTEGER, finding TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS windows_by_task ON task_windows(task)")
    db.execute("INSERT INTO task_windows VALUES(?,?,?,?,?,?,?,?,?,NULL)",
               (read_id,task["id"],_key(task["body"]),_key(reader),reader[0],
                result["start"],result["end"],result["line"],result["last_line"]))
    db.execute("DELETE FROM task_windows WHERE task=? AND rowid <= "
               "(SELECT rowid FROM task_windows WHERE task=? ORDER BY rowid DESC LIMIT 1 OFFSET 32)",
               (task["id"],task["id"]))


def _live(db, item, plan, read_id=None):
    if not _available(db):
        return
    current = db.execute("SELECT state,body FROM tasks WHERE id=?", (item["id"],)).fetchone()
    if (not current or current["state"] not in ("queued","running","review","blocked")
            or json.loads(current["body"]) != item["body"]):
        raise ValueError("任务已变化，请重新获取上下文")
    routed = {s["path"]:s["sha256"] for s in plan["sources"]}
    rows = db.execute("""SELECT w.*,r.source,r.sha256 FROM task_windows w JOIN context_reads r
        ON w.read_id=r.id AND w.task=r.task_id WHERE w.task=? AND w.revision=?
        AND r.brief_sha256=? AND (? IS NULL OR w.read_id=?) ORDER BY w.rowid DESC""",
        (item["id"], _key(item["body"]), plan["brief_sha256"], read_id, read_id))
    for row in rows:
        if routed.get(row["source"]) == row["sha256"]:
            yield row


def current_findings(exchange, item, plan):
    """Reuse the existing planner's verification. It has just checked every routed hash."""
    notes = []
    with exchange.connect() as db:
        db.execute("BEGIN")
        for row in _live(db,item,plan):
            if row["finding"]:
                notes.append({k:row[k] for k in (
                    "read_id","author","source","sha256","line","last_line","start","end","finding")})
                if len(notes) == 3:
                    break
    return notes


def publish(exchange, task_id, read_id, finding, reader):
    from context_routes import plan_context
    from pool_import import _sensitive_labels
    if not reader[0] or not isinstance(read_id,str) or len(read_id)!=32:
        raise ValueError("请使用当前客户端自己的任务片段回执")
    if not isinstance(finding,str) or len(finding)>240 or _sensitive_labels(finding):
        raise ValueError("请提供 240 字以内的非敏感结论")
    finding = finding.strip()
    item, task_text = exchange._context_task(task_id)
    plan = plan_context(str(exchange.project), task_text) if finding else None
    with exchange.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if finding:
            row = next(_live(db,item,plan,read_id),None)
            if row is None or row["owner"] != _key(reader):
                raise ValueError("片段回执不属于当前身份或版本已变化")
        if not _available(db) or db.execute(
                "UPDATE task_windows SET finding=? WHERE task=? AND read_id=? AND owner=?",
                (finding or None,task_id,read_id,_key(reader))).rowcount != 1:
            raise ValueError("无法更新该片段回执")
    return dict(read_id=read_id,shared=bool(finding))
