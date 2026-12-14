"""Singapore calendar periods for actual input and output token observations."""
from datetime import timedelta


def period_starts(day):
    if not day:
        raise ValueError("请选择统计截止日期")
    return {"today": day, "week": day - timedelta(days=day.weekday()), "month": day.replace(day=1)}


def token_report(starts, rows, incomplete):
    """Aggregate daily ledger rows or individual readings, keeping missing values distinct from zero."""
    end = starts["today"].isoformat()
    periods = {name: dict(start=start.isoformat(), end=end, calls=0, input=None, output=None, partial=incomplete)
               for name, start in starts.items()}
    for row in rows:
        for period in periods.values():
            if not period["start"] <= row["day"] <= end:
                continue
            period["calls"] += row["calls"]
            for key in ("input", "output"):
                if row[key] is not None:
                    period[key] = (period[key] or 0) + row[key]
                if row["measured_" + key] < row["calls"]:
                    period["partial"] = True
    for period in periods.values():
        if not period["calls"] and not incomplete:
            period.update(input=0, output=0)
        measured = [period[key] for key in ("input", "output") if period[key] is not None]
        period["total"] = sum(measured) if measured else None
    return dict(as_of=end, periods=periods)
