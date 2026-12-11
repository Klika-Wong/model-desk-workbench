"""Read the current Gemini assistant turn from the project's native append-only session."""
import json
import os
from pathlib import Path
import re

LIMIT = 4 * 1024 * 1024


def _session_file(project, session):
    root = Path.home() / ".gemini"
    registry = root / "projects.json"
    if registry.stat().st_size > LIMIT:
        return None
    projects = json.loads(registry.read_bytes()).get("projects", {})
    wanted = Path(project).resolve()
    slug = next((value for key, value in projects.items() if Path(key) == wanted), None)
    if not isinstance(slug, str) or not re.fullmatch(r"[\w.-]+", slug) or slug in (".", ".."):
        return None
    folder = root / "tmp" / slug
    marker = folder / ".project_root"
    if marker.stat().st_size > 32768 or Path(marker.read_text(encoding="utf-8-sig").strip()) != wanted:
        return None
    for file in (folder / "chats").glob(f"session-*-{session[:8]}.jsonl"):
        if file.resolve() != file or not file.is_file():
            continue
        with file.open("rb") as stream:
            header = stream.readline(65536)
        if header.endswith(b"\n") and json.loads(header).get("sessionId") == session:
            return file
    return None


def cursor(project, session):
    try:
        path = _session_file(project, session)
        if path:
            stat = path.stat()
            return path, stat.st_ino, stat.st_size
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        pass
    return None


def _content(value):
    if isinstance(value, list):
        return "".join(part.get("text", "") for part in value if isinstance(part, dict))
    return value if isinstance(value, str) else ""


def actual_model(project, session, before, answer, *, resumed):
    """A resumed session requires an observed cursor, a new user turn and matching final text."""
    if resumed and before is None:
        return ""
    try:
        path = _session_file(project, session)
        if not path:
            return ""
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            offset = 0
            if before:
                if (path, stat.st_ino) != before[:2]:
                    return ""
                offset = before[2]
            if not 0 < stat.st_size - offset <= LIMIT:
                return ""
            stream.seek(offset)
            delta = stream.read(LIMIT + 1)
            if len(delta) > LIMIT or not delta.endswith(b"\n"):
                return ""
        saw_user, candidates = False, {}
        for line in delta.splitlines():
            row = json.loads(line)
            update = row.get("$set", {})
            if any(sid != session for sid in (row.get("sessionId"), update.get("sessionId")) if sid is not None):
                return ""
            if row.get("type") == "user":
                saw_user = True
                candidates.clear()
            if not saw_user:
                continue
            if row.get("type") == "gemini" and row.get("id"):
                candidates[row["id"]] = row
            if "messages" in update:
                # A snapshot can contain the entire past session. Only refresh current IDs.
                candidates = {item["id"]: item for item in update["messages"]
                              if item.get("id") in candidates and item.get("type") == "gemini"}
            for patch in row.get("$patch", {}).get("updates", []):
                if patch.get("id") in candidates:
                    candidates[patch["id"]].update(patch)
        matching = [item.get("model") for item in candidates.values()
                    if _content(item.get("content")).strip() == answer.strip()]
        if len(matching) == 1 and isinstance(matching[0], str) and re.fullmatch(r"[A-Za-z0-9._:/-]{1,150}", matching[0]):
            return matching[0]
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError, KeyError):
        pass
    return ""

