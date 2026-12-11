"""Project-scoped copies of skills shared with native clients."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from uuid import uuid4

from memory_flow import _unlinked

SOURCES = (".workbench", ".agents", ".codex", ".claude", ".gemini", ".opencode", ".workbuddy")
LIBRARY = Path(__file__).resolve().parents[2] / "desktop/skill-library"
TARGETS = {"antigravity": ".agents", "codex": ".codex", "claude": ".claude",
           "gemini": ".gemini", "opencode": ".opencode", "workbuddy": ".workbuddy"}


def _files(folder):
    _unlinked(folder)
    if not folder.is_dir() or not (folder / "SKILL.md").is_file():
        raise ValueError("技能目录缺少 SKILL.md")
    files = sorted(path for path in folder.rglob("*") if path.is_file())
    if len(files) > 100 or sum(path.stat().st_size for path in files) > 2 * 1024 * 1024:
        raise ValueError("技能文件超过共享上限")
    if any(path.is_symlink() or path.stat().st_nlink != 1 for path in files):
        raise ValueError("技能包含链接文件")
    for path in folder.rglob("*"):
        _unlinked(path)
        if path.is_symlink() or path.name in (".git", "node_modules", "__pycache__"):
            raise ValueError("技能包含不适合共享的目录")
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(folder).as_posix().encode())
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _registry(project):
    path = project / ".workbench/shared-skills.json"
    _unlinked(path)
    return path, json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _save(path, entries):
    path.parent.mkdir(exist_ok=True)
    temp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def manage(project, source, target, action):
    project = Path(project).resolve(strict=True)
    if target not in TARGETS or action not in ("share", "update", "unshare"):
        raise ValueError("未知的技能共享操作或客户端")
    if not isinstance(source, str):
        raise ValueError("请选择项目中的技能文件")
    source = Path(source)
    if not source.is_absolute() or source.name != "SKILL.md" or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", source.parent.name):
        raise ValueError("请选择项目中的技能文件")
    folder = source.parent
    allowed = [project / root / "skills" / folder.name for root in SOURCES]
    allowed.append(LIBRARY / folder.name)
    if folder not in allowed:
        raise ValueError("技能来源不属于当前项目")
    destination = project / TARGETS[target] / "skills" / folder.name
    # The target roots are project-local, so native user skill stores stay untouched.
    for path in (folder.parent.parent, folder.parent, folder, destination.parent.parent,
                 destination.parent, destination, project / ".workbench"):
        _unlinked(path)
    registry, entries = _registry(project)
    managed_folders = {project / TARGETS[host] / "skills" / name
                       for key in entries if "/" in key
                       for host, name in [key.split("/", 1)] if host in TARGETS}
    if folder in managed_folders:
        raise ValueError("请选择原始项目技能，不能再次共享受管副本")
    key = target + "/" + folder.name
    previous = entries.get(key)
    if action == "share" and previous:
        raise ValueError("技能已共享，请使用更新")
    if action != "share" and (not previous or previous.get("source") != str(source)):
        raise ValueError("没有对应的受管共享")
    if previous and (not destination.is_dir() or _files(destination) != previous["digest"]):
        raise ValueError("目标技能已被修改，请先核对")
    if not previous and destination.exists():
        raise ValueError("目标客户端已有同名技能")
    current = _files(folder) if action != "unshare" else None
    destination.parent.mkdir(parents=True, exist_ok=True)
    staged = destination.with_name(destination.name + "." + uuid4().hex + ".tmp")
    backup = destination.with_name(destination.name + "." + uuid4().hex + ".old")
    try:
        if action != "unshare":
            shutil.copytree(folder, staged)
            if _files(staged) != current:
                raise ValueError("复制期间技能内容发生变化")
        if previous:
            os.replace(destination, backup)
        try:
            if action != "unshare":
                os.replace(staged, destination)
                entries[key] = {"source": str(source), "digest": current}
            else:
                entries.pop(key)
            _save(registry, entries)
        except BaseException:
            if destination.exists():
                shutil.rmtree(destination)
            if backup.exists():
                os.replace(backup, destination)
            raise
    finally:
        if staged.exists():
            shutil.rmtree(staged)
        if backup.exists():
            shutil.rmtree(backup)
    return state(project)


def state(project):
    project = Path(project).resolve(strict=True)
    _, entries = _registry(project)
    result = {}
    for key, record in entries.items():
        if "/" not in key:
            continue
        target, name = key.split("/", 1)
        if target not in TARGETS or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", name):
            continue
        destination = project / TARGETS[target] / "skills" / name
        source = Path(record["source"])
        try:
            allowed = [project / root / "skills" / name / "SKILL.md" for root in SOURCES]
            allowed.append(LIBRARY / name / "SKILL.md")
            if source not in allowed:
                continue
            status = "ready" if _files(destination) == record["digest"] else "changed"
            if status == "ready" and _files(source.parent) != record["digest"]:
                status = "update"
        except (OSError, ValueError):
            status = "changed"
        result[key] = {"source": str(source), "destination": str(destination), "status": status}
    return result
