"""Retention of workbench-owned, project-scoped history. No source files are unlinked."""
from calendar import monthrange
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from memory_flow import _unlinked

DEFAULT = {"mode": "manual", "days": 90, "next_at": None}
GROUPS = ("runs", "tasks", "dialogues", "calls", "context", "feedback", "native")
UTC = timezone.utc


def _days(value):
    if type(value) is not int or not 1 <= value <= 3650:
        raise ValueError("保留天数须为 1 至 3650 的整数")
    return value


def next_run(at, mode, days):
    if mode in ("manual", "never"):
        return None
    if mode == "custom":
        return (at + timedelta(days=days)).isoformat()
    month = at.month + 3
    year, month = at.year + (month - 1) // 12, (month - 1) % 12 + 1
    return at.replace(year=year, month=month, day=min(at.day, monthrange(year, month)[1])).isoformat()


def status(store):
    return {"project": str(store.project), "policy": store.get_value("history_policy", DEFAULT),
            "last_cleanup": store.get_value("history_cleanup")}


def task_cache(store):
    with store.connect() as db:
        db.execute("ATTACH DATABASE ? AS calls", (str(store.ledger.exchange.database),))
        items = db.execute("""
            SELECT task,host,COUNT(*) AS turns,MAX(activity_at) AS updated_at,
                SUM(length(CAST(question || answer || receipt || changed AS BLOB))) AS bytes,
                CASE WHEN count(r)=count(*) THEN sum(r) END AS cache_read_tokens,
                CASE WHEN count(w)=count(*) THEN sum(w) END AS cache_write_tokens
            FROM (SELECT t.*, COALESCE(json_extract(t.usage,'$.cache_read_tokens'),
                               json_extract(s.usage,'$.cache_read_tokens')) AS r,
                              COALESCE(json_extract(t.usage,'$.cache_write_tokens'),
                               json_extract(s.usage,'$.cache_write_tokens')) AS w
                  FROM task_dialogue_turns t LEFT JOIN calls.native_usage_supplements s ON s.call_id='dialog-' || t.id)
            GROUP BY task,host ORDER BY updated_at DESC,task,host LIMIT 100
        """)
        return {"project": str(store.project), "items": [dict(row) for row in items]}


@contextmanager
def _snapshot(store):
    with store.connect() as db:
        files = {"ex": store.ledger.exchange.database, "arc": store.archive.path}
        feedback = store.project / ".workbench/feedback.sqlite3"
        if feedback.exists():
            files["fb"] = feedback
        for schema, path in files.items():
            for suffix in ("", "-journal", "-wal", "-shm"):
                target = Path(str(path) + suffix)
                _unlinked(target)
                if target.exists() and target.stat().st_nlink != 1:
                    raise ValueError("拒绝链接历史数据库")
            db.execute(f"ATTACH DATABASE ? AS {schema}", (str(path),))
        db.execute("BEGIN IMMEDIATE")
        yield db, "fb" in files


def _kv(db, key, default=None):
    row = db.execute("SELECT data FROM v6_kv WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def _put(db, key, value):
    db.execute("INSERT OR REPLACE INTO v6_kv VALUES(?,?)", (key, json.dumps(value)))


def _plan(db, has_feedback, cutoff):
    db.execute("CREATE TEMP TABLE owners (id PRIMARY KEY, parent NOT NULL, old INTEGER NOT NULL)")
    db.execute("""INSERT INTO owners SELECT t.id,t.id,coalesce(t.state IN ('accepted','cancelled')
        AND julianday(h.at)<julianday(?),0) FROM ex.tasks t LEFT JOIN ex.history_task_clock h ON h.id=t.id""", (cutoff,))
    db.execute("""INSERT INTO owners SELECT run_id,run_id,coalesce(state IN ('accepted','cancelled')
        AND (coalesce(json_extract(data,'$.worktree_path'),'')='' OR json_extract(data,'$.worktree_closed')=1)
        AND julianday(json_extract(data,'$.updated_at'))<julianday(?),0) FROM v6_runs""", (cutoff,))
    db.execute("""INSERT INTO owners SELECT s.run_id || ':' || s.stage_id,s.run_id,o.old
        FROM v6_stages s JOIN owners o ON o.id=s.run_id""")
    # A recent follow-up, pending delivery, native call or context read protects the entire task family.
    db.execute("""WITH activity(task,stamp,open) AS (
        SELECT task,activity_at,status IN ('pending','unknown') FROM task_dialogue_turns UNION ALL
        SELECT json_extract(metadata,'$.task_id'),recorded_at,result IS NULL FROM ex.call_records UNION ALL
        SELECT task_id,created_at,0 FROM ex.agy_turns UNION ALL
        SELECT task_id,recorded_at,0 FROM ex.context_reads UNION ALL
        SELECT task_id,created_at,0 FROM arc.blocks)
        UPDATE owners SET old=0 WHERE parent IN
        (SELECT o.parent FROM activity a JOIN owners o ON o.id=a.task
        WHERE a.open OR coalesce(julianday(a.stamp)>=julianday(?),1))""", (cutoff,))
    db.execute("CREATE TEMP TABLE candidates (category TEXT,id TEXT,size INTEGER,PRIMARY KEY(category,id))")
    queries = {
        "runs": """SELECT r.run_id,length(CAST(r.data AS BLOB))+coalesce((SELECT sum(length(CAST(data AS BLOB)))
            FROM v6_stages WHERE run_id=r.run_id),0) FROM v6_runs r JOIN owners o ON o.id=r.run_id WHERE o.old""",
        "tasks": """SELECT t.id,length(CAST(t.body || coalesce(t.result,'') || coalesce(t.review,'') AS BLOB))
            FROM ex.tasks t JOIN owners o ON o.id=t.id WHERE o.old""",
        "dialogues": """SELECT t.id,length(CAST(question || answer || receipt || changed || usage AS BLOB))
            FROM task_dialogue_turns t JOIN owners o ON o.id=t.task WHERE o.old""",
        "calls": """SELECT c.id,length(CAST(c.metadata || c.result || coalesce(c.review,'') AS BLOB))
            FROM ex.call_records c LEFT JOIN owners o ON o.id=json_extract(c.metadata,'$.task_id')
            WHERE c.result IS NOT NULL AND julianday(c.recorded_at)<julianday(:cutoff)
            AND coalesce(o.old,1) AND NOT EXISTS (SELECT 1 FROM ex.agy_turn_calls l JOIN ex.agy_turns a
            ON a.id=l.turn_id LEFT JOIN owners p ON p.id=a.task_id WHERE l.call_id=c.id AND coalesce(p.old,0)=0)""",
        "context": """WITH RECURSIVE kept(id,sources) AS (
            SELECT b.id,b.sources FROM arc.blocks b LEFT JOIN owners o ON o.id=b.task_id
            WHERE coalesce(julianday(b.created_at)>=julianday(:cutoff),1)
            OR (b.task_id IS NOT NULL AND coalesce(o.old,0)=0)
            OR EXISTS (SELECT 1 FROM task_dialogue_turns d LEFT JOIN owners p ON d.task=p.id
                       WHERE d.native=b.session_id AND coalesce(p.old,0)=0)
            UNION SELECT b.id,b.sources FROM kept k JOIN json_each(k.sources) s JOIN arc.blocks b ON b.id=s.value)
            SELECT id,length(CAST(content || sources AS BLOB)) FROM arc.blocks WHERE id NOT IN (SELECT id FROM kept)""",
        "native": """SELECT key,length(CAST(data AS BLOB)) FROM v6_kv WHERE key GLOB 'benefit_native_v1:*'
            AND julianday(json_extract(data,'$.end'))<julianday(:cutoff)""",
    }
    if has_feedback:
        queries["feedback"] = """SELECT id,length(CAST(title || detail || note AS BLOB)) FROM fb.feedback
            WHERE state IN ('closed','resolved') AND julianday(updated)<julianday(:cutoff)"""
    for group, query in queries.items():
        db.execute("INSERT INTO candidates SELECT :group,q.* FROM (" + query + ") q", {"group": group, "cutoff": cutoff})
    groups = {r[0]: (r[1], r[2]) for r in db.execute(
        "SELECT category,count(*),sum(size) FROM candidates GROUP BY category")}
    signature = sha256()
    for row in db.execute("SELECT category,id,size FROM candidates ORDER BY category,id"):
        signature.update(json.dumps(tuple(row), separators=(",", ":")).encode("utf-8") + b"\n")
    return [{"id": k, "count": groups.get(k, (0, 0))[0], "bytes": groups.get(k, (0, 0))[1]}
            for k in GROUPS], signature.hexdigest()


def _remove(db, has_feedback, cutoff):
    def ids(group):
        return f"(SELECT id FROM candidates WHERE category='{group}')"
    calls, tasks = ids("calls"), ids("tasks")
    db.execute(f"""INSERT OR IGNORE INTO ex.history_pruned_calls
        SELECT id FROM ex.call_records WHERE id IN {calls}
        AND json_extract(metadata,'$.record_origin') GLOB '*-native-jsonl'""")
    db.execute(f"""INSERT OR REPLACE INTO history_pruned_profiles
        SELECT key,json_extract(data,'$.end') FROM v6_kv WHERE key IN {ids('native')}""")
    db.execute(f"DELETE FROM v6_kv WHERE key IN (SELECT 'context_source:' || id FROM candidates WHERE category='context')")
    for table in ("codex_resume_baselines", "native_usage_supplements", "agy_turn_calls"):
        db.execute(f"DELETE FROM ex.{table} WHERE call_id IN {calls}")
    db.execute(f"DELETE FROM ex.agy_turn_calls WHERE turn_id IN (SELECT id FROM ex.agy_turns WHERE task_id IN {tasks})")
    db.execute(f"DELETE FROM ex.agy_turns WHERE task_id IN {tasks}")
    for table in ("submissions", "context_reads", "task_handoffs"):
        db.execute(f"DELETE FROM ex.{table} WHERE task_id IN {tasks}")
    db.execute(f"DELETE FROM v6_stages WHERE run_id IN {ids('runs')}")
    db.execute("""DELETE FROM v6_kv WHERE key IN (SELECT 'agy_session:' || ? || ':' || id
                  FROM candidates WHERE category='tasks')""", (str(db.execute("SELECT project FROM ex.meta").fetchone()[0]).casefold(),))
    for table, pk, group in (("ex.history_task_clock","id","tasks"), ("ex.tasks","id","tasks"),
            ("v6_runs","run_id","runs"), ("task_dialogue_turns","id","dialogues"),
            ("ex.call_records","id","calls"), ("arc.blocks","id","context"), ("v6_kv","key","native")):
        db.execute(f"DELETE FROM {table} WHERE {pk} IN {ids(group)}")
    if has_feedback:
        db.execute(f"DELETE FROM fb.feedback WHERE id IN {ids('feedback')}")


def manage(store, action, data, *, at=None):
    at = at or datetime.now(UTC)
    if action == "settings":
        mode = data.get("mode")
        if mode not in ("manual", "quarterly", "custom", "never"):
            raise ValueError("未知清理方式")
        days = _days(data.get("days", 90))
        if mode == "quarterly":
            days = 90
        with store.connect(write=True) as db:
            old = _kv(db, "history_policy", DEFAULT)
            if old["mode"] != mode or old["days"] != days:
                _put(db, "history_policy", {"mode": mode, "days": days, "next_at": next_run(at, mode, days)})
                db.execute("DELETE FROM v6_kv WHERE key='history_preview'")
        return status(store)
    with _snapshot(store) as (db, has_feedback):
        policy = _kv(db, "history_policy", DEFAULT)
        if policy["mode"] == "never":
            if action == "automatic":
                return None
            raise ValueError("当前策略为永不清理")
        if action == "automatic":
            if not policy["next_at"] or datetime.fromisoformat(policy["next_at"]) > at:
                return None
            days = policy["days"]
        else:
            days = _days(data.get("days"))
        cutoff = (at - timedelta(days=days)).isoformat()
        if action == "cleanup":
            preview = _kv(db, "history_preview", {})
            if (not preview or not isinstance(data.get("token"), str) or data["token"] != preview["token"]
                or preview["days"] != days or datetime.fromisoformat(preview["expires"]) <= at):
                raise ValueError("清理预览已过期，请重新预览")
            cutoff = preview["cutoff"]
        groups, fingerprint = _plan(db, has_feedback, cutoff)
        total = sum(group["count"] for group in groups)
        if action == "preview":
            token = sha256((str(store.project) + cutoff + fingerprint).encode()).hexdigest()
            _put(db, "history_preview", dict(token=token, signature=fingerprint, days=days, cutoff=cutoff,
                                             expires=(at+timedelta(minutes=15)).isoformat()))
            return dict(project=str(store.project), days=days, cutoff=cutoff, token=token, eligible=total,
                        total_bytes=sum(group["bytes"] for group in groups), groups=groups)
        if action == "cleanup" and fingerprint != preview["signature"]:
            raise ValueError("历史记录已变化，请重新预览")
        if action not in ("cleanup", "automatic"):
            raise ValueError("无效的历史清理操作")
        _remove(db, has_feedback, cutoff)
        result = dict(at=at.isoformat(), removed=total)
        _put(db, "history_cleanup", result)
        if action == "automatic":
            _put(db, "history_policy", dict(policy, next_at=next_run(at, policy["mode"], days)))
        db.execute("DELETE FROM v6_kv WHERE key='history_preview'")
        return result


def scheduled_projects(service, stop):
    """Check only a single indexed setting per registered database while the desktop is open."""
    import logging
    from v6_store import V6Store
    while not stop.is_set():
        try:
            paths = {service.root, *(Path(r["path"]) for r in service.roots())}
            for project in paths:
                if stop.is_set():
                    return
                db_path = project / ".workbench-connector/v6_workbench.sqlite3"
                if not db_path.is_file():
                    continue
                try:
                    _unlinked(db_path)
                    if db_path.stat().st_nlink != 1:
                        continue
                    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
                        row = conn.execute("SELECT data FROM v6_kv WHERE key='history_policy'").fetchone()
                    due = row and json.loads(row[0]).get("next_at")
                    if due and datetime.fromisoformat(due) <= datetime.now(UTC):
                        manage(V6Store(project), "automatic", {})
                except (OSError, sqlite3.Error, ValueError) as exc:
                    logging.getLogger(__name__).warning("历史清理稍后重试 (%s)", type(exc).__name__)
        except (OSError, ValueError) as exc:
            logging.getLogger(__name__).warning("历史清理目录稍后重试 (%s)", type(exc).__name__)
        stop.wait(3600)

