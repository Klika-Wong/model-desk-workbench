"""Non-overwriting, idempotent migration for this workbench's historical stores."""
from contextlib import closing
from datetime import datetime, timezone
import argparse
import json
from pathlib import Path
import sqlite3
import uuid

from feedback_inbox import FeedbackInbox
from memory_flow import _validated_project, _unlinked
from v6_store import V6Store


def snapshot(source, target):
    _unlinked(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(target)) as dst:
            src.backup(dst)


def merge_table(source, target, table):
    if not source.is_file():
        return dict(imported=0, conflicts=0)
    added, conflicts = 0, 0
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(target)) as dst, dst:
            columns = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
            if columns != [r[1] for r in dst.execute(f"PRAGMA table_info({table})")]:
                raise ValueError(f"{table} 字段不一致，停止迁移")
            for row in src.execute(f"SELECT * FROM {table}"):
                old = dst.execute(f"SELECT * FROM {table} WHERE id=?", (row[0],)).fetchone()
                if old:
                    conflicts += old != row
                    continue
                dst.execute(f"INSERT INTO {table} VALUES ({','.join('?' for _ in columns)})", row)
                added += 1
    return dict(imported=added, conflicts=conflicts)


def migrate(source, home):
    source, home = _validated_project(source), _validated_project(home)
    if source == home:
        raise ValueError("来源和目标必须不同")
    store = V6Store(home)
    FeedbackInbox(home)
    archive = home / "历史记录" / ("迁入前快照-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
    for root, label in ((source, "来源"), (home, "目标")):
        for rel in (".workbench-connector/exchange.sqlite3", ".workbench-connector/v6_workbench.sqlite3",
                    ".workbench/feedback.sqlite3", ".workbench-memory/index.sqlite3", ".workbench-memory/context_archive.sqlite3"):
            if (root / rel).is_file():
                snapshot(root / rel, archive / label / rel)
    report = dict(source=str(source), target=str(home), archive=str(archive),
                  at=datetime.now(timezone.utc).isoformat())
    report["calls"] = merge_table(archive / "来源/.workbench-connector/exchange.sqlite3", store.ledger.exchange.database, "call_records")
    report["feedback"] = merge_table(archive / "来源/.workbench/feedback.sqlite3", home / ".workbench/feedback.sqlite3", "feedback")
    existing = store.memory._load_events()
    known = {e.get("event_id"): e for e in existing}
    seqs = {e["seq"] for e in existing}
    incoming, conflicts = [], 0
    src_events = source / ".workbench-memory/events"
    if src_events.is_dir():
        _unlinked(src_events)
        for path in sorted(src_events.glob("*.jsonl")):
            _unlinked(path)
            raw = path.read_bytes()
            backup = archive / "来源/.workbench-memory/events" / path.name
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(raw)
            for line in raw.decode("utf-8").splitlines():
                if not line.strip():
                    continue
                event = json.loads(line)
                eid = event.get("event_id")
                if eid in known:
                    conflicts += known[eid] != event
                elif event["seq"] in seqs:
                    conflicts += 1
                else:
                    incoming.append(event)
                    known[eid] = event
                    seqs.add(event["seq"])
    if incoming:
        output = store.memory.events_dir / ("migrated-" + uuid.uuid4().hex + ".jsonl")
        output.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in incoming), encoding="utf-8")
    store.memory.rebuild_index()
    report["memory"] = dict(imported_events=len(incoming), conflicts=conflicts)
    # Original task schemas remain in the consistent archive, not converted into runnable V6 tasks.
    tasks_db = archive / "来源/.workbench-connector/exchange.sqlite3"
    if tasks_db.is_file():
        with closing(sqlite3.connect(tasks_db.as_uri() + "?mode=ro", uri=True)) as db:
            report["legacy_tasks_archived"] = db.execute("SELECT count(*) FROM tasks").fetchone()[0]
    receipt = home / ".workbench/migration-receipt.json"
    _unlinked(receipt)
    previous = json.loads(receipt.read_text(encoding="utf-8")) if receipt.is_file() else []
    receipt.write_text(json.dumps([*previous, report], ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--home", required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.source, args.home), ensure_ascii=False, indent=2))
