"""Local skill manifests and invocation summaries exposed by the project hub."""
from pathlib import Path

from memory_flow import _unlinked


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


def invocation_page(ledger, limit=20, offset=0):
    page = ledger.page(limit, offset)
    rows = []
    for call in page["calls"]:
        meta = call["metadata"]
        result = call.get("result") or {}
        applied = result.get("applied_config")
        reported = applied.get("model") if isinstance(applied, dict) else None
        rows.append(dict(applied_model=reported if isinstance(reported, str) else None, id=call["id"], at=call["recorded_at"], task=call.get("linked_task") or meta["task_id"],
                         host=meta["agent"], model=meta["model"], origin=meta.get("record_origin"),
                         outcome=result.get("outcome"), duration_ms=result.get("duration_ms"),
                         observations=[dict(metric=o["metric"], value=o["value"], quality=o["quality"])
                                       for o in result.get("observations", [])]))
    return dict(project=page["project"], total=page["total"], calls=rows)
