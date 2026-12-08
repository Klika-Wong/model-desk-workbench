"""Workspace-owned references and a single script-maintained project document."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import sqlite3
import uuid
from contextlib import closing

from memory_flow import _validated_project, _unlinked
from v6_store import safe_relative

LOCK = threading.RLock()
BEGIN, END = "<!-- workbench:begin -->", "<!-- workbench:end -->"
IGNORED = {".git", ".runtime", ".venv", "venv", "node_modules", "__pycache__", ".workbench-connector", ".workbench-memory"}


def read_json(path, default):
    if not path.is_file():
        return default
    _unlinked(path)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sources(home, project):
    catalog = read_json(Path(home) / "desktop/memory-sources.json", {}).get("sources", [])
    mounted = read_json(Path(project) / ".workbench/mounts.json", [])
    result = []
    for item in catalog + mounted:
        path = str(Path(item["path"]).absolute())
        registration = next((x for x in mounted if str(x["path"]).casefold() == path.casefold()), {})
        if not any(x["path"].casefold() == path.casefold() for x in result):
            result.append(dict(id=hashlib.sha256(path.casefold().encode()).hexdigest()[:16],
                               name=item.get("name") or Path(path).name, path=path,
                               mounted=any(str(x["path"]).casefold() == path.casefold() for x in mounted),
                               exists=Path(path).is_dir(), kind=item.get("kind", "reference"),
                               native_status=registration.get("native_status"), alias=registration.get("alias")))
    return result


def mount(home, project, path, name=""):
    target = _validated_project(path)
    folder = Path(project) / ".workbench"
    _unlinked(folder)
    folder.mkdir(exist_ok=True)
    output = folder / "mounts.json"
    _unlinked(output)
    with LOCK:
        items = read_json(output, [])
        registration = next((x for x in items if str(x["path"]).casefold() == str(target).casefold()), None)
        if registration is None:
            registration = dict(path=str(target), name=name or target.name, kind="reference")
            items.append(registration)
        alias = "workbench-" + hashlib.sha256(str(target).casefold().encode()).hexdigest()[:10]
        config_dir = Path(project) / ".opencode"
        _unlinked(config_dir)
        config_dir.mkdir(exist_ok=True)
        config = config_dir / "opencode.json"
        _unlinked(config)
        reference = {"path": str(target), "description": f"{name or target.name}：按任务读取所需文件，先遵循来源目录 AGENTS.md；不要全库加载。"}
        if (config_dir / "opencode.jsonc").exists():
            snippet = folder / "opencode-reference.json"
            _unlinked(snippet)
            pending = read_json(snippet, {"references": {}})
            pending["references"][alias] = reference
            snippet.write_text(json.dumps(pending, ensure_ascii=False, indent=2), encoding="utf-8")
            registration.update(native_status="merge_required", alias=alias)
        else:
            current = read_json(config, {"$schema": "https://opencode.ai/config.json"})
            before = json.dumps(current, ensure_ascii=False, sort_keys=True)
            current.setdefault("references", {})[alias] = reference
            if not config.exists() or json.dumps(current, ensure_ascii=False, sort_keys=True) != before:
                if config.exists():
                    (folder / ("opencode-before-" + uuid.uuid4().hex + ".json")).write_bytes(config.read_bytes())
                config.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
            registration.update(native_status="registered", alias=alias)
        output.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    return sources(home, project)


def source_files(home, project, source_id):
    source = next((s for s in sources(home, project) if s["id"] == source_id), None)
    if not source or not source["mounted"] or not source["exists"]:
        raise ValueError("资料来源不存在")
    root = _validated_project(source["path"])
    entries = []
    for directory, folders, names in os.walk(root):
        folders[:] = [n for n in sorted(folders) if n not in IGNORED and
                      not (Path(directory) / n).is_symlink() and not (Path(directory) / n).is_junction()]
        for name in sorted(names):
            target = Path(directory) / name
            if target.suffix.lower() not in (".md", ".txt", ".json", ".yaml", ".yml", ".zip"):
                continue
            if target.is_symlink() or target.is_junction():
                continue
            rel = target.relative_to(root).as_posix()
            entries.append(dict(path=rel, size=target.stat().st_size, archive=target.suffix.lower() == ".zip"))
            if len(entries) >= 1500:
                return dict(source=source, entries=entries, truncated=True)
    return dict(source=source, entries=entries, truncated=False)


def source_read(home, project, source_id, relative):
    source = next((s for s in sources(home, project) if s["id"] == source_id), None)
    if not source or not source["mounted"]:
        raise ValueError("来源未登记")
    target = safe_relative(_validated_project(source["path"]), relative)
    if target.suffix.lower() not in (".md", ".txt") or not target.is_file():
        raise ValueError("这里只预览 Markdown 或文本原文")
    with target.open("rb") as stream:
        raw = stream.read(128_001)
    text = raw[:128_000].decode("utf-8-sig", "replace")
    if re.search(r"(?im)^\s*agent_read:\s*forbidden\s*$", text[:4096]):
        return dict(path=str(target), content="此文件标记为人类专属，请在原目录中查看。", restricted=True)
    return dict(path=str(target), content=text, truncated=len(raw) > 128_000,
                sha256=hashlib.sha256(raw).hexdigest() if len(raw) <= 128_000 else None)


def document(home, store, write=False):
    project = store.project
    path = project / "PROJECT_CONTEXT.md"
    _unlinked(path)
    text = path.read_text(encoding="utf-8-sig") if path.is_file() else f"# {project.name}\n\n## 项目说明\n\n在这里维护目标、约定和验收标准。\n"
    if write:
        items = sources(home, project)
        lines = [BEGIN, "## 工作区记录（脚本维护）", "", f"工作目录：`{project}`",
                 f"记录更新时间：{datetime.now(timezone.utc).isoformat()}", "",
                 "任务、用量、记忆索引均保存在本工作目录；资料挂载引用原路径，原文不复制。", "",
                 "### 已挂载资料"]
        lines += [f"- [{s['name']}]({Path(s['path']).as_uri()}) · {'可用' if s['exists'] else '路径缺失'}"
                  for s in items if s["mounted"]] or ["- 暂无。"]
        lines += ["", "### 任务记录", "| 任务 | 状态 | 阶段 |", "| --- | --- | --- |"]
        for run in store.list_runs():
            title = str(run["title"]).replace("|", "\\|").replace("\n", " ")
            stages = "；".join(f"{s['title']}={s['state']}" for s in run["stages"]).replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {title} | {run['state']} | {stages} |")
        lines += ["", "### 机器记录路径",
                  "- `.workbench/mounts.json`：本工作区的资料引用。",
                  "- `.workbench-connector/v6_workbench.sqlite3`：任务、恢复历史与原生用量快照。",
                  "- `.workbench-connector/exchange.sqlite3`：逐次调用台账。",
                  "- `.workbench-memory/`：本项目记忆事件与可重建索引。", "",
                  "### match: 项目导航 记忆架构 文件夹架构", "- .workbench/项目导航.md", END]
        block = "\n".join(lines)
        with LOCK:
            if BEGIN in text and END in text:
                text = text[:text.index(BEGIN)] + block + text[text.index(END) + len(END):]
            else:
                text = text.rstrip() + "\n\n" + block + "\n"
            temp = path.with_suffix(".md." + uuid.uuid4().hex + ".tmp")
            _unlinked(temp)
            temp.write_text(text, encoding="utf-8")
            os.replace(temp, path)
    return dict(path=str(path), exists=path.is_file(), content=text)


def import_desktop_projects(store):
    """Import valid desktop registrations once, keeping roots.json authoritative afterwards."""
    home = store.project
    source = home / "desktop/workspace.json"
    if not source.is_file() or store.get_value("desktop_projects_imported"):
        return
    try:
        catalog = read_json(source, {})
    except (OSError, ValueError):
        return
    rows = catalog.get("projects") if isinstance(catalog, dict) else None
    if not isinstance(rows, list):
        return
    target = home / ".workbench/roots.json"
    _unlinked(target)
    roots = read_json(target, [])
    if not isinstance(roots, list):
        raise ValueError("工作目录登记文件格式错误")
    seen = {home, *(Path(r["path"]) for r in roots if isinstance(r, dict) and isinstance(r.get("path"), str))}
    added = []
    for row in rows:
        raw = row.get("path") if isinstance(row, dict) else None
        if not isinstance(raw, str) or not Path(raw).is_absolute():
            continue
        try:
            path = _validated_project(raw)
        except (OSError, ValueError):
            continue
        if path in seen:
            continue
        label = row.get("name")
        added.append(dict(path=str(path), name=label.strip() if isinstance(label, str) and label.strip() else path.name))
        seen.add(path)
    if added:
        target.parent.mkdir(exist_ok=True)
        temp = target.with_name(f"roots-{uuid.uuid4().hex}.tmp")
        try:
            temp.write_text(json.dumps(roots + added, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
    store.set_value("desktop_projects_imported", True)


def overview(home, store):
    root = store.project
    return dict(home=str(home), project=str(root), document=document(home, store),
                sources=sources(home, root),
                runtime_paths=dict(tasks=str(root / ".workbench-connector"), memory=str(root / ".workbench-memory")),
                native=store.get_value("opencode_native", None),
                inventory=record_inventory(root),
                migrations=[dict(at=r.get("at"), counts={key: r.get(key, {}) for key in
                                ("calls", "feedback", "memory")}, archived_tasks=r.get("legacy_tasks_archived"))
                            for r in read_json(root / ".workbench/migration-receipt.json", [])])


def legacy_memory(home):
    data = read_json(Path(home) / "desktop/memory.json", {})
    entries = []
    for space in data.get("spaces", []):
        for entry in space.get("entries", []):
            text = entry.get("content") or entry.get("body") or entry.get("text") or entry.get("summary") or ""
            entries.append(dict(space=space.get("name", ""), title=entry.get("title", entry.get("id", "")),
                                text=str(text), source="desktop/memory.json"))
    return dict(entries=entries)


def legacy_tasks(home):
    home = _validated_project(home)
    receipts = read_json(home / ".workbench/migration-receipt.json", [])
    if not receipts:
        return dict(tasks=[])
    archive = _validated_project(receipts[-1]["archive"])
    if not archive.is_relative_to(home / "历史记录"):
        raise ValueError("历史快照路径超出范围")
    database = archive / "来源/.workbench-connector/exchange.sqlite3"
    _unlinked(database)
    if not database.is_file():
        return dict(tasks=[])
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id,state,body,result,review FROM tasks ORDER BY rowid").fetchall()
    return dict(tasks=[dict(id=r[0], state=r[1], specification=json.loads(r[2]),
                            result=json.loads(r[3]) if r[3] else None,
                            review=json.loads(r[4]) if r[4] else None) for r in rows])


def record_inventory(home):
    """Count known stores, never load task bodies or infer that migration completed."""
    home = Path(home)
    receipts = read_json(home / ".workbench/migration-receipt.json", [])
    roots = [home]
    for receipt in receipts:
        snapshot = Path(receipt.get("archive", "")) / "来源"
        if snapshot.is_relative_to(home / "历史记录") and snapshot.is_dir() and snapshot not in roots:
            _unlinked(snapshot)
            roots.append(snapshot)
    result = []
    for root in roots:
        item = dict(path=str(root), counts={}, errors=[])
        for relative, table, label in (
                (".workbench-connector/v6_workbench.sqlite3", "v6_runs", "V6任务"),
                (".workbench-connector/exchange.sqlite3", "call_records", "调用记录"),
                (".workbench-memory/index.sqlite3", "entries", "记忆索引"),
                (".workbench/feedback.sqlite3", "feedback", "反馈")):
            db = root / relative
            if not db.is_file():
                item["counts"][label] = None
                continue
            try:
                _unlinked(db)
                with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                    item["counts"][label] = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            except (OSError, ValueError, sqlite3.Error):
                item["counts"][label] = None
                item["errors"].append(f"{label}格式未识别")
        result.append(item)
    return result
