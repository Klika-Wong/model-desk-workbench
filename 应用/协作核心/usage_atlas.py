"""Federated, read-only monthly views of registered project SQLite ledgers."""
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import calendar
import json
import sqlite3

from call_ledger import apply_usage_corrections, executed_candidates, undispatched
from memory_flow import _unlinked
from token_periods import period_starts, token_report


def _route_label(raw, field):
    if not raw:
        return None
    attempts = executed_candidates(json.loads(raw))
    return " → ".join(dict.fromkeys(a[field] for a in attempts)) or None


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
    hourly = query.get("view") == "hours"
    graph = query.get("view") == "contributions" or hourly
    metric = query.get("metric", "requests")
    if metric not in ("requests", "input_tokens", "output_tokens", "reasoning_tokens", "cache_read_tokens", "duration_ms"):
        raise ValueError("未知统计指标")
    quality = query.get("quality", "actual") if graph else "actual"
    if quality not in ("actual", "estimated"):
        raise ValueError("未知计量口径")
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    where = f"recorded_at >= ? AND recorded_at < ? AND strftime('%Y-%m', recorded_at, '+8 hours') = ? AND ({native}) = ?"
    args = [(first - timedelta(days=2)).isoformat(), (last + timedelta(days=3)).isoformat(), month, int(source == "native")]
    if graph and not hourly:
        where = where.replace("strftime('%Y-%m', recorded_at, '+8 hours')", "strftime('%Y', recorded_at, '+8 hours')")
        args[:3] = [(date(first.year,1,1)-timedelta(days=2)).isoformat(),
                    (date(first.year,12,31)+timedelta(days=3)).isoformat(), str(first.year)]
    local_day = "date(recorded_at,'+8 hours')"
    periods = None
    if query.get("view") == "token-totals":
        periods = period_starts(date.fromisoformat(day) if day else None)
        start = min(periods.values())
        end = periods["today"]
        where = f"recorded_at >= ? AND recorded_at < ? AND {local_day} BETWEEN ? AND ? AND ({native}) = ?"
        args = [(start - timedelta(days=2)).isoformat(), (end + timedelta(days=3)).isoformat(),
                start.isoformat(), end.isoformat(), int(source == "native")]
    elif day and selected and not graph:
        where += f" AND {local_day} = ?"
        args.append(day)
    if "hour" in query:
        hour = int(query["hour"])
        if periods or graph or not day or not selected or not 0 <= hour <= 23:
            raise ValueError("请选择项目、日期和有效小时")
        where += " AND CAST(strftime('%H',recorded_at,'+8 hours') AS INTEGER)=?"
        args.append(hour)

    # Exclude only explicit zero-request reservations from usage views. Keep the
    # underlying receipts in the ledger and skip Python decoding for native logs.
    if source == "workbench":
        where += """ AND CASE WHEN instr(result,'v6-executor') > 0
                    THEN NOT undispatched(result) ELSE 1 END"""

    def observed(metric, document="result"):
        return f"""(SELECT SUM(json_extract(value,'$.value')) FROM json_each({document},'$.observations')
                    WHERE json_extract(value,'$.quality')='{quality}' AND json_extract(value,'$.metric')='{metric}')"""
    fields = f"{observed('input_tokens')} AS input, {observed('output_tokens')} AS output"
    rows, calls, hours = [], [], []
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
                views = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='view'")}
                source_table = "call_records"
                if "measured_calls" in views:
                    with_extra = "dialogue_measured_calls" in views
                    source_table = "dialogue_measured_calls" if with_extra else "measured_calls"
                    extra = "additional_native_usage" if with_extra else "NULL"
                    conn.create_function("correct_usage", 3, lambda raw, supplement, baseline:
                        json.dumps(apply_usage_corrections(json.loads(raw), supplement, baseline)))
                    source_table = f"""(SELECT id,metadata,recorded_at,
                        CASE WHEN resume_baseline IS NULL AND {extra} IS NULL THEN result
                             ELSE correct_usage(result,{extra},resume_baseline) END AS result FROM {source_table})"""
                conn.create_function("route_label", 2, _route_label, deterministic=True)
                conn.create_function("undispatched", 1, lambda raw: undispatched(json.loads(raw)), deterministic=True)
                route_json = """CASE WHEN json_extract(metadata,'$.record_origin')='single_run'
                    THEN json_extract(result,'$.failover_attempts') END"""

                def identity(field, original):
                    return ("coalesce(CASE WHEN json_extract(metadata,'$.record_origin')='single_run' "
                            f"THEN route_label(json_extract(result,'$.failover_attempts'),'{field}') END,"
                            f"json_extract(metadata,'$.{original}'))")
                host, model = identity("host", "agent"), identity("model", "model")
                if graph:
                    value = observed(metric)
                    if quality == "actual" and metric == "requests":
                        value = "1"
                    elif quality == "actual" and metric == "duration_ms":
                        value = f"coalesce({value},json_extract(result,'$.duration_ms'))"
                    elif metric not in ("requests", "duration_ms"):
                        # For historical receipts without itemized measurements the
                        # outer join keeps the logical row under its full route label.
                        source_table += f""" LEFT JOIN json_each({route_json}) AS attempt
                            ON json_type(attempt.value,'$.observations')='array'
                            AND json_extract(attempt.value,'$.outcome')!='blocked'"""
                        value = observed(metric, "coalesce(attempt.value,result)")
                        host = f"coalesce(json_extract(attempt.value,'$.host'),{host})"
                        model = f"coalesce(json_extract(attempt.value,'$.model'),{model})"
                    fields_graph = f"{host} host, {model} model, {value} value"
                    sql = f"""SELECT day,host,model,count(*) calls,count(value) measured,sum(value) value
                              FROM (SELECT {local_day} day,{fields_graph} FROM {source_table} WHERE {where})
                              GROUP BY day,host,model ORDER BY day,host,model"""
                    item.update(status="ready", days=[] if hourly else [dict(r) for r in conn.execute(sql,args)])
                    if day:
                        sql = f"""SELECT hour,host,model,count(*) calls,count(value) measured,sum(value) value FROM
                                (SELECT CAST(strftime('%H',recorded_at,'+8 hours') AS INTEGER) hour,{fields_graph}
                                 FROM {source_table} WHERE {where} AND {local_day}=?) GROUP BY hour,host,model"""
                        hours.extend(dict(r, project=path) for r in conn.execute(sql,[*args,day]))
                    continue
                daily = f"""SELECT day, count(*) AS calls, sum(input) AS input, sum(output) AS output,
                        count(input) AS measured_input, count(output) AS measured_output
                        FROM (SELECT {local_day} AS day, {fields} FROM {source_table} WHERE {where})
                        GROUP BY day ORDER BY day"""
                item.update(status="ready", days=[dict(r) for r in conn.execute(daily, args)])
                if selected and not periods:
                    sql = f"""SELECT id, recorded_at, {host} AS host,
                        {model} AS model, json_extract(result,'$.outcome') AS outcome,
                        {fields} FROM {source_table} WHERE {where}
                        ORDER BY julianday(recorded_at) DESC,id DESC LIMIT 50 OFFSET ?"""
                    calls = [dict(r) for r in conn.execute(sql, [*args, offset])]
        except (OSError, ValueError, sqlite3.Error):
            item.update(status="unavailable", days=[])
    if periods:
        return token_report(periods, (day for project in rows for day in project["days"]),
                            any(project["status"] == "unavailable" for project in rows))
    return dict(month=month, day_count=calendar.monthrange(first.year, first.month)[1],
                projects=rows, calls=calls, offset=offset, hours=hours)
