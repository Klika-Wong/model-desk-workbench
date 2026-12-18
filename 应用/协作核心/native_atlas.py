"""Map native usage records to the same calendar, hourly and detail views as project ledgers."""
import calendar
from collections import defaultdict
from datetime import date, timedelta
import os
from pathlib import Path

from company_usage import company
from token_periods import period_starts, token_report

METRICS = {"input_tokens": "inp", "output_tokens": "out", "cache_read_tokens": "cache",
           "reasoning_tokens": "reasoning", "duration_ms": "duration"}


def native_atlas(reader, query):
    month = query["month"]
    first = date.fromisoformat(month + "-01")
    if month != first.isoformat()[:7] or not 2 <= first.year <= 9998:
        raise ValueError("月份格式应为 YYYY-MM")
    last = first + timedelta(days=calendar.monthrange(first.year, first.month)[1])
    day = date.fromisoformat(query["day"]) if query.get("day") else None
    if day and not first <= day < last:
        raise ValueError("请选择本月日期")
    annual = query.get("view") == "contributions"
    periods = period_starts(day) if query.get("view") == "token-totals" else None
    hourly = query.get("view") == "hours"
    selected = query.get("project")
    metric = query.get("metric", "requests")
    if metric not in METRICS and metric != "requests":
        raise ValueError("未知统计指标")
    if query.get("quality", "actual") != "actual":
        raise ValueError("原生记录仅提供实测口径")
    hour = int(query["hour"]) if "hour" in query else None
    if hour is not None and (annual or hourly or periods or not day or not selected or not 0 <= hour <= 23):
        raise ValueError("请选择项目、日期和有效小时")
    offset = int(query.get("offset", 0))
    if not 0 <= offset <= 100000000:
        raise ValueError("无效分页")
    if annual:
        first, last = date(first.year, 1, 1), date(first.year + 1, 1, 1)
    elif periods:
        first, last = min(periods.values()), day + timedelta(days=1)
    elif day:
        first, last = day, day + timedelta(days=1)
    with reader.lock:
        records, errors = reader._records(first, last)
    known = {r["path"]: r["name"] for r in reader.roots() if r["path"]} if reader.roots else {}
    def normalized(path):
        return os.path.normcase(os.path.normpath(path.removeprefix("\\\\?\\")))

    canonical = {normalized(path): path for path in known}
    roots = sorted(canonical, key=len, reverse=True)
    def attributed(raw):
        if not raw or raw == "@unassigned":
            return "@unassigned"
        key = normalized(raw)
        if key in canonical:
            return canonical[key]
        for root in roots:
            if key.startswith(root.rstrip(os.sep) + os.sep):
                return canonical[root]
        return key

    if selected:
        selected = attributed(selected)
    if periods:
        # Keep only daily sums, so the breakdown and headline use the same deduplicated records.
        by_host = defaultdict(dict)
        for (host, _, _), reading in records.items():
            if selected and attributed(reading.project) != selected:
                continue
            key = reading.stamp.date().isoformat()
            row = by_host[host].setdefault(key, dict(day=key, calls=0, input=None, output=None,
                                                     measured_input=0, measured_output=0))
            row["calls"] += 1
            for name, value in (("input", reading.inp), ("output", reading.out)):
                if value is not None:
                    row[name] = (row[name] or 0) + value
                    row["measured_" + name] += 1
        failed_hosts = {error.split(" ", 1)[0] if error.startswith("AntiGravity ") else error for error in errors}
        report = token_report(periods, (row for days in by_host.values() for row in days.values()), bool(errors))
        report["by_host"] = [
            dict(host=host, periods=token_report(periods, by_host[host].values(), host in failed_hosts)["periods"])
            for host in sorted(by_host.keys() | failed_hosts)
        ]
        report["coverage_note"] = "仅计入已同步到本机的用量；未同步的网页和云端用量无法统计。"
        return report
    names = dict(known)
    if selected:
        names.setdefault(selected, "未标注项目" if selected == "@unassigned" else Path(selected).name or selected)
    days = defaultdict(list)
    grouped = {}
    bills = {}
    details = []
    for (host, sid, rid), r in records.items():
        project = attributed(r.project)
        names.setdefault(project, "未标注项目" if project == "@unassigned" else Path(r.project).name or project)
        if selected and project != selected:
            continue
        if hour is not None and hour != r.stamp.hour:
            continue
        day_key = r.stamp.date().isoformat()
        key = (project, day_key, r.stamp.hour if hourly else None, host, r.model)
        group = grouped.setdefault(key, dict(day=day_key, host=host, model=r.model, calls=0, measured=0, value=None))
        value = 1 if metric == "requests" else getattr(r, METRICS[metric])
        group["calls"] += 1
        if value is not None:
            group["measured"] += 1
            group["value"] = (group["value"] or 0) + value
        if annual or (hourly and day):
            bill = bills.setdefault(company(r.model), dict(amounts={}, missing=0, calls=0))
            bill["calls"] += 1
            if r.amount is None:
                bill["missing"] += 1
            else:
                bill["amounts"][r.unit] = bill["amounts"].get(r.unit, 0) + r.amount
        elif not hourly and selected:
            details.append(dict(id=repr((host,sid,rid)), recorded_at=r.stamp.isoformat(),
                input=r.inp, output=r.out, model=r.model, host=host, outcome=r.outcome))
    hours = []
    for (path, _, h, _, _), group in grouped.items():
        if hourly:
            hours.append(dict(group, hour=h, project=path))
        else:
            days[path].append(group)
    details.sort(key=lambda c: (c["recorded_at"], c["id"]), reverse=True)
    options = [dict(path=p, name=n) for p,n in sorted(names.items(), key=lambda pair: pair[1].casefold())]
    projects = [dict(p, status="ready" if p["path"] in days else "empty", days=days[p["path"]])
                for p in options if not selected or p["path"] == selected]
    return dict(month=month, hours=hours, projects=projects, available_projects=options,
                calls=details[offset:offset+50], offset=offset, errors=sorted(errors),
                billing=[dict(company=k, **v) for k,v in sorted(bills.items())])
