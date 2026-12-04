"""Federated, read-only monthly views of registered project SQLite ledgers."""
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import calendar
import json
import sqlite3

from memory_flow import _unlinked


def usage_atlas(roots, query):
    month = query.get("month") or date.today().strftime("%Y-%m")
    first = date.fromisoformat(month + "-01")
    if not 2 <= first.year <= 9998 or month != first.strftime("%Y-%m"):
        raise ValueError("月份格式应为 YYYY-MM")
    source = query.get("source", "workbench")
    if source not in ("workbench", "native"):
        raise ValueError("未知用量来源")
    projects = {r["path"]: r["name"] for r in roots}
    selected = query.get("project")
    if selected is not None and selected not in projects:
        raise ValueError("请选择已登记项目")
    offset = int(query.get("offset", 0))
    if offset < 0 or offset > 100000000:
        raise ValueError("无效分页")
    day = query.get("day", "")
    if day and (not day.startswith(month + "-") or date.fromisoformat(day).isoformat() != day):
        raise ValueError("请选择本月日期")
    # Count each call once. Actual token sums stay NULL for unmeasured calls.
    native = "coalesce(json_extract(metadata,'$.record_origin'),'') LIKE '%-native-jsonl'"
    # Range narrows the indexed scan; the day cushion covers stored UTC offsets.
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    where = f"recorded_at >= ? AND recorded_at < ? AND strftime('%Y-%m', recorded_at, '+8 hours') = ? AND ({native}) = ?"
    args = [(first - timedelta(days=2)).isoformat(), (last + timedelta(days=3)).isoformat(), month, int(source == "native")]
    local_day = "date(recorded_at,'+8 hours')"
    if day and selected:
        where += f" AND {local_day} = ?"
        args.append(day)
    def observed(metric):
        return f"""(SELECT SUM(json_extract(value,'$.value')) FROM json_each(result,'$.observations')
                    WHERE json_extract(value,'$.quality')='actual' AND json_extract(value,'$.metric')='{metric}')"""
    fields = f"{observed('input_tokens')} AS input, {observed('output_tokens')} AS output"
    rows, calls = [], []
    for path, name in projects.items():
        if selected and selected != path:
            continue
        item = dict(name=name, path=path, days=[], status="empty")
        rows.append(item)
        db = Path(path) / ".workbench-connector" / "exchange.sqlite3"
        try:
            for suffix in ("", "-wal", "-shm", "-journal"):
                file = Path(str(db) + suffix)
                _unlinked(file)
                if file.exists() and file.stat().st_nlink > 1:
                    raise ValueError("拒绝链接台账")
            if not db.is_file():
                continue
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("BEGIN")
                if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='call_records'").fetchone():
                    continue
                daily = f"""SELECT day, count(*) AS calls, sum(input) AS input, sum(output) AS output,
                        count(input) AS measured_input, count(output) AS measured_output
                        FROM (SELECT {local_day} AS day, {fields} FROM call_records WHERE {where})
                        GROUP BY day ORDER BY day"""
                item.update(status="ready", days=[dict(r) for r in conn.execute(daily, args)])
                if selected:
                    sql = f"""SELECT id, recorded_at, json_extract(metadata,'$.agent') AS host,
                        json_extract(metadata,'$.model') AS model, json_extract(result,'$.outcome') AS outcome,
                        {fields} FROM call_records WHERE {where}
                        ORDER BY julianday(recorded_at) DESC,id DESC LIMIT 50 OFFSET ?"""
                    calls = [dict(r) for r in conn.execute(sql, [*args, offset])]
        except (OSError, ValueError, sqlite3.Error):
            item.update(status="unavailable", days=[])
    return dict(month=month, day_count=calendar.monthrange(first.year, first.month)[1],
                projects=rows, calls=calls, offset=offset)
