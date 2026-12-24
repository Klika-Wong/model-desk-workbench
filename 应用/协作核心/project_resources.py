"""Local skill manifests and invocation summaries exposed by the project hub."""
import json
import os
from collections import OrderedDict
from threading import Lock
from time import monotonic
from pathlib import Path

from memory_flow import _unlinked


def reference_examples(query="", limit=2, *, include_tags=False):
    """Small opt-in hints from the workbench library. Never execute a recipe."""
    from skill_sharing import LIBRARY
    folder = LIBRARY / "workbench-reference"
    index = folder / "references/index.json"
    try:
        for path in (LIBRARY, folder, index.parent, index):
            _unlinked(path)
        with index.open("rb") as stream:
            raw = stream.read(32769)
        if len(raw) > 32768:
            return []
        rows = json.loads(raw)
    except (OSError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    text = query.strip().casefold()
    matches = []
    for row in rows:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and 0 < len(row[k]) <= 120
                                                 for k in ("start", "end", "shortcut", "detail")):
            continue
        tags = row.get("tags")
        if not isinstance(tags, list) or not all(isinstance(t, str) and t for t in tags):
            continue
        detail = Path(row["detail"])
        if len(detail.parts) != 2 or detail.parts[0] != "references" or detail.suffix != ".md":
            continue
        score = sum(len(t) for t in set(tags) if t.casefold() in text)
        if text and not score and text not in (row["start"] + row["end"]).casefold():
            continue
        item = {k: row[k] for k in ("start", "end", "shortcut", "detail")}
        if include_tags:
            item["tags"] = tags
        matches.append((score, item))
    return [row for _, row in sorted(matches, key=lambda x: -x[0])[:limit]]


def learned_examples(project, query="", limit=2, *, include_tags=False, ranked=False):
    """Only small, repeated combinations from accepted runs in the bound project."""
    from collections import Counter
    from contextlib import closing
    import sqlite3
    from pool_files import check_db
    from task_policy import TOOL_LABELS
    db_path = Path(project) / ".workbench-connector" / "v6_workbench.sqlite3"
    counts, seen = Counter(), set()
    allowed = set(TOOL_LABELS.values())
    try:
        check_db(db_path)
        if not db_path.is_file():
            return []
        with closing(sqlite3.connect(db_path.as_uri()+"?mode=ro", uri=True, timeout=.08)) as db:
            rows = db.execute("""SELECT e.run_id,e.steps,e.delivered
                FROM (SELECT rowid AS recent,run_id,stage_id,steps,delivered FROM v6_examples
                      ORDER BY rowid DESC LIMIT 48) e
                JOIN v6_runs r ON r.run_id=e.run_id AND r.state='accepted'
                JOIN v6_stages s ON s.run_id=e.run_id AND s.stage_id=e.stage_id AND s.state='accepted'
                WHERE length(e.steps)<=200 ORDER BY e.recent DESC""")
            for rid, steps, delivered in rows:
                if not isinstance(steps, str):
                    continue
                seq = tuple(steps.split("|"))
                if not 2 <= len(seq) <= 8 or not set(seq) <= allowed or len(set(seq)) < 2:
                    continue
                key = (seq, bool(delivered))
                if (rid, key) not in seen:
                    counts[key] += 1
                    seen.add((rid, key))
    except (ValueError, OSError, sqlite3.Error):
        return []
    examples = []
    text = query.strip().casefold()
    starts = set()
    for (seq, delivered), count in counts.most_common():
        if count < 2:
            continue
        start = "项目经验 · " + seq[0]
        end = "文件产物已验收" if delivered else "任务已验收"
        tags = ["项目经验", "历史组合", *dict.fromkeys(seq), end]
        if text and not any(tag in text or text in tag for tag in tags):
            continue
        if not ranked and start in starts:
            continue
        starts.add(start)
        row = dict(start=start, end=end, shortcut=" → ".join(seq) + f"（近期 {count} 个已验收任务，可跳过或调整）")
        if include_tags:
            row["tags"] = tags
        if ranked:
            row.update(accepted_runs=count, method=" → ".join(seq))
        examples.append(row)
        if len(examples) >= limit:
            break
    return examples


def matching_examples(project, query):
    static = reference_examples(query)
    if len(static) == 2:
        return static
    return static + learned_examples(project, query, 2-len(static))


def skill_catalog(project, home=None):
    home = Path(home or Path.home())
    rows = []
    from skill_sharing import LIBRARY
    _unlinked(LIBRARY)
    if LIBRARY.is_dir():
        for path in LIBRARY.glob("*/SKILL.md"):
            if path.is_file():
                rows.append(dict(name=path.parent.name, source="工作台", scope="工作台", path=str(path)))
    for scope, base in (("项目", Path(project)), ("用户", home)):
        for folder in (".workbench", ".agents", ".codex", ".claude", ".gemini", ".opencode", ".workbuddy"):
            directory = base / folder / "skills"
            _unlinked(directory)
            if not directory.is_dir():
                continue
            manifests = list(directory.glob("*/SKILL.md"))
            if folder == ".codex":
                manifests.extend(directory.glob(".system/*/SKILL.md"))
            for path in manifests:
                if path.is_file():
                    rows.append(dict(name=path.parent.name, source=folder, scope=scope, path=str(path)))
    # Cached plugin versions are discoverable manifests, not project assignments.
    cache = home / ".codex/plugins/cache"
    _unlinked(cache)
    if cache.is_dir():
        for path in cache.glob("*/*/*/skills/*/SKILL.md"):
            if path.is_file():
                plugin = path.parents[3].name
                version = path.parents[2].name
                rows.append(dict(name=path.parent.name, source=plugin + " " + version,
                                 scope="插件缓存", path=str(path)))
    return sorted(rows, key=lambda r: (r["name"].casefold(), r["scope"], r["source"]))


# Only discovery metadata is reusable. Sharing, membership and accepted-run checks stay live.
_catalogs = OrderedDict()
_catalog_lock = Lock()


def discovery(project, *, refresh=False):
    from skill_sharing import LIBRARY
    key = (Path(project).resolve(), Path.home(), LIBRARY)
    with _catalog_lock:
        cached = _catalogs.get(key)
        if not refresh and cached and monotonic() < cached[0]:
            _catalogs.move_to_end(key)
            return [row.copy() for row in cached[1]]
    rows = skill_catalog(key[0], key[1])
    with _catalog_lock:
        _catalogs.pop(key, None)
        if len(rows) <= 2048:
            _catalogs[key] = (monotonic() + 15, tuple(row.copy() for row in rows))
            while len(_catalogs) > 3:
                _catalogs.popitem(last=False)
    return rows


def compact_skills(skills):
    """Factor repeated directory paths and origin labels out of the desktop index."""
    roots, rows = {}, []
    for skill in skills:
        path = Path(skill["path"])
        prefix = str(path.parent.parent) + os.sep
        suffix = skill["path"][len(prefix) + len(skill["name"]):]
        key = (prefix, suffix, skill["source"], skill["scope"])
        row = dict(name=skill["name"], root=roots.setdefault(key, len(roots)))
        if skill.get("examples"):
            row["examples"] = skill["examples"]
        rows.append(row)
    return dict(skills=rows, roots=[dict(prefix=a, suffix=b, source=c, scope=d) for a,b,c,d in roots])


def catalog_page(project, query="", offset=0, view="full", refresh=False):
    from skill_sharing import LIBRARY
    if offset < 0 or view not in ("full", "index", "hints"):
        raise ValueError("技能视图或页起点无效")
    if view == "hints":
        examples = matching_examples(project, query) if query.strip() else []
        return dict(project=str(project), total=len(examples), skills=[],
                    examples=[dict(start=r["start"], end=r["end"]) for r in examples[offset:]])
    if query.startswith("参考 ") and query[3:].strip():
        examples = matching_examples(project, query[3:])
        return dict(project=str(project), total=len(examples), skills=[],
                    examples=examples[offset:], base=str(LIBRARY / "workbench-reference"))
    # Keep the original full response fresh for clients that open a path directly.
    rows = discovery(project, refresh=refresh) if view == "index" else skill_catalog(project)
    term = query.casefold()
    matches = [r for r in rows if term in r["name"].casefold()]
    page = matches[offset:offset+20]
    if view == "index":
        page = [dict(name=r["name"], scope=r["scope"], source=r["source"]) for r in page]
    result = dict(project=str(project), total=len(matches), skills=page)
    if query.strip() and not offset:
        examples = matching_examples(project, query)
        if examples:
            result["examples"] = [dict(start=e["start"], end=e["end"]) for e in examples]
    return result


def invocation_page(ledger, limit=20, offset=0):
    from call_ledger import undispatched
    page = ledger.page(limit, offset)
    rows = []
    for call in page["calls"]:
        meta = call["metadata"]
        result = call.get("result") or {}
        applied = result.get("applied_config")
        reported = applied.get("model") if isinstance(applied, dict) else None
        if (meta.get("record_origin") == "instrumented" and meta.get("usage_profile") == "v6-native-stream"
                and result.get("failover_attempts")):
            # Each row is one routed attempt, not the final model for the whole route.
            reported = None if undispatched(result) else meta["model"]
        rows.append(dict(applied_model=reported if isinstance(reported, str) else None, id=call["id"], at=call["recorded_at"], task=call.get("linked_task") or meta["task_id"],
                         host=meta["agent"], model=meta["model"], origin=meta.get("record_origin"),
                         outcome=result.get("outcome"), duration_ms=result.get("duration_ms"),
                         observations=[dict(metric=o["metric"], value=o["value"], quality=o["quality"])
                                       for o in result.get("observations", [])]))
    return dict(project=page["project"], total=page["total"], calls=rows)
