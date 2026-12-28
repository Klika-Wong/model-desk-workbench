"""Read-only room status plus persisted desktop presentation preferences."""
from __future__ import annotations

import json
import threading
from pathlib import Path

from first_use import settings_dir, write_json
import worktree_runner

_LOCK = threading.Lock()
_CHOICES = {
    "mode": ("light", "pro"),
    "sky": ("harbor", "dawn", "forest", "night"),
    "layout": ("tower", "gallery", "single"),
    "motion": ("normal", "quiet", "still"),
}
_FLAGS = ("external", "guided", "labels", "reactions")
_ACTORS = "chatgpt claude deepseek gemini grok qwen glm kimi doubao ernie minimax hunyuan metamuse mimo mistral".split()


def _check(body):
    if not isinstance(body, dict):
        raise ValueError("请检查房间设置")
    for key, value in body.items():
        if key in _CHOICES and value in _CHOICES[key]:
            continue
        if key in _FLAGS and type(value) is bool:
            continue
        if key == "order" and isinstance(value, list) and len(value) <= 512 and all(
                isinstance(p, str) and 0 < len(p) <= 1024 for p in value) and len(set(value)) == len(value):
            continue
        if key == "custom" and isinstance(value, dict) and len(value) <= 512:
            for path, room in value.items():
                if not isinstance(path, str) or not 0 < len(path) <= 1024 or not isinstance(room, dict):
                    raise ValueError("房间数据无效")
                if room.keys() - {"decor", "actor", "name", "plant"}:
                    raise ValueError("不支持的房间选项")
                if (room.get("actor", "") not in ["", *_ACTORS] or
                    type(room.get("decor", 0)) is not int or not 0 <= room.get("decor", 0) < 8 or
                    not isinstance(room.get("name",""), str) or len(room.get("name","")) > 28 or
                    type(room.get("plant", True)) is not bool):
                    raise ValueError("房间设置无效")
            continue
        raise ValueError("不支持的房间设置")
    return body


def _load(path):
    try:
        return _check(json.loads(path.read_text("utf-8")))
    except (FileNotFoundError, ValueError, TypeError):
        return {}


def handle(service, method, path, data):
    file = settings_dir() / "project-rooms.json"
    with _LOCK:
        prefs = _load(file)
        if path == "habitat/preferences" and method in ("GET", "POST"):
            if method == "POST":
                prefs.update(_check(data))
                write_json(file, prefs)
            classic = Path(__file__).resolve().parents[1] / "前端v6/dist/cabin/palette/0d-wall.webp"
            return {"preferences": prefs, "classic": classic.is_file()}
    if method != "POST" or set(data) != {"paths"}:
        raise ValueError("房间读取参数无效")
    paths = data["paths"]
    if (not isinstance(paths, list) or not 1 <= len(paths) <= 4 or
            not all(isinstance(p, str) for p in paths) or len(set(paths)) != len(paths)):
        raise ValueError("请选择一至四个项目")
    index = worktree_runner.workspace_directory_index(service.root)
    allowed = {str(p): p for p, row in index.items() if row.get("available")}
    if not all(p in allowed for p in paths):
        raise ValueError("目录已移除或不可用，请刷新工作目录")
    # Resolve from the registry only. Never open a path supplied directly by the caller.
    roots = tuple(allowed[p] for p in paths)
    key = roots, prefs.get("external", False)
    with service.lock:
        from cabin_events import Fleet
        if getattr(service, "_room_page", None) != key:
            service._room_fleet = Fleet(roots, Path.home(), key[1])
            service._room_page = key
        reader = service._room_fleet
    result = reader.snapshot()
    return result