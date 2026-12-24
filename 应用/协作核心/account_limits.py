"""Read native quota observations without model calls or access to credentials."""
from datetime import datetime, timedelta, timezone
from itertools import islice
from pathlib import Path
import json
import math


def percent_left(used):
    if type(used) not in (int, float) or not math.isfinite(used) or not 0 <= used <= 100:
        return None
    return round(100 - used, 2)


def codex_limits(root, now):
    # Recent sessions only; read bounded tails, never load full transcripts into memory.
    local_day = now.astimezone(timezone(timedelta(hours=8))).date()
    utc_day = now.astimezone(timezone.utc).date()
    days = {day - timedelta(days=offset) for day in (local_day, utc_day) for offset in range(7)}
    candidates = []
    for day in sorted(days, reverse=True):
        directory = Path(root) / day.strftime("%Y/%m/%d")
        paths = sorted(directory.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in islice(paths, 6):
            try:
                with path.open("rb") as stream:
                    stream.seek(0, 2)
                    stream.seek(max(0, stream.tell() - 256 * 1024))
                    lines = stream.read().splitlines()
            except OSError:
                continue
            for line in reversed(lines):
                if b'"rate_limits"' not in line:
                    continue
                try:
                    event = json.loads(line)
                    payload = event.get("payload") or {}
                    limits = payload.get("rate_limits")
                    if event.get("type") != "event_msg" or payload.get("type") != "token_count" or not isinstance(limits, dict):
                        continue
                    stamp = datetime.fromisoformat(event["timestamp"])
                    if stamp.tzinfo is None:
                        continue
                except (KeyError, ValueError, TypeError, AttributeError):
                    continue
                meters = []
                for name in ("primary", "secondary"):
                    window = limits.get(name) or {}
                    if not isinstance(window, dict):
                        continue
                    reset, minutes = window.get("resets_at"), window.get("window_minutes")
                    left = percent_left(window.get("used_percent"))
                    if left is not None and type(minutes) is int and minutes > 0 and type(reset) in (int, float) and reset > now.timestamp():
                        meters.append(dict(minutes=minutes, remaining=left))
                if meters:
                    candidates.append((stamp, meters))
                    break
    if candidates:
        stamp, meters = max(candidates, key=lambda item: item[0])
        return dict(source="Codex · token_count", observed_at=stamp.isoformat(), meters=meters)
    return None


def account_limits(store, sessions_root):
    now = datetime.now(timezone.utc)
    try:
        codex = codex_limits(sessions_root, now)
    except OSError:
        codex = None
    native = store.get_value("opencode_native") or {}
    limits = native.get("limits") or {}
    meters = []
    for name, item in (limits.get("go") or {}).items():
        if isinstance(item, dict) and (value := percent_left(item.get("percent"))) is not None:
            meters.append(dict(label=name, remaining=value, reset=item.get("resetsAt")))
    budgets = [dict(spent=b["spent"], limit=b["limit"]) for b in limits.get("budgets") or []
               if isinstance(b, dict) and all(type(b.get(k)) in (int, float) for k in ("spent","limit"))]
    return dict(codex=codex, opencode=dict(source="OpenCode · usage/limits",
        observed_at=native.get("observed_at"), meters=meters, budgets=budgets))
