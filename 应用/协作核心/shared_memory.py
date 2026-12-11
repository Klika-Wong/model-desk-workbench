"""Import explicitly selected project memory into the shared event stream."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import unicodedata

from memory_flow import _unlinked
from pool_import import _sensitive_labels

# Only project-scoped notes and project instructions are eligible for discovery.
LOCATIONS = (("Claude", "CLAUDE.md"), ("Claude", ".claude/CLAUDE.md"),
             ("Claude", ".claude/memory/*.md"), ("Claude", ".claude/rules/*.md"),
             ("Codex", ".codex/memories/*.md"), ("Agent", "AGENTS.md"),
             ("Gemini", "GEMINI.md"), ("Gemini", ".gemini/memory/*.md"),
             ("OpenCode", ".opencode/memory/*.md"), ("WorkBuddy", ".workbuddy/memory/*.md"),
             ("DeepSeek Harness", ".dsh/memory/*.md"), ("Antigravity", ".antigravity/memory/*.md"),
             ("Cursor", ".cursor/rules/*.mdc"), ("GitHub Copilot", ".github/copilot-instructions.md"),
             ("Windsurf", ".windsurf/rules/*.md"), ("Cline", ".clinerules/*.md"))
LIMIT = 1024 * 1024


def discover(project):
    sources = []
    from project_memory_priority import block
    route_only = block(True)
    for client, pattern in LOCATIONS:
        for path in sorted(project.glob(pattern)):
            if path.name in ("AGENTS.md","GEMINI.md","CLAUDE.md"):
                _unlinked(path)
                if path.is_file() and path.stat().st_size == len(route_only) and path.read_bytes() == route_only:
                    continue
            relative = path.relative_to(project).as_posix()
            sources.append(dict(client=client, path=relative))
    native = claude_directory(project)
    if native:
        for path in sorted(native.glob("*.md")):
            sources.append(dict(client="Claude", path="@claude/" + path.name))
    for path in sorted(codex_summaries().glob("*.md")):
        try:
            _unlinked(path)
            if path.stat().st_nlink != 1:
                continue
            with path.open("rb") as stream:
                header = stream.read(4096).decode("utf-8-sig", errors="ignore").splitlines()
            cwd = next((s[5:].strip().removeprefix("\\\\?\\") for s in header[:8] if s.startswith("cwd: ")), "")
            if cwd and Path(cwd).is_absolute() and Path(cwd).resolve() == project:
                sources.append(dict(client="Codex", path="@codex/" + path.name))
        except (OSError, ValueError):
            continue
    return sources


def claude_directory(project):
    # Claude encodes project paths into directory names. Distinct paths can collide.
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    slug = re.sub(r"[^a-zA-Z0-9]", "-", str(project))
    directory = config / "projects" / slug / "memory"
    if not directory.is_dir():
        return None
    registry = config / ".claude.json" if os.environ.get("CLAUDE_CONFIG_DIR") else Path.home() / ".claude.json"
    try:
        projects = json.loads(registry.read_bytes()).get("projects", {})
        matching = {Path(p).resolve() for p in projects if Path(p).is_absolute() and
                    re.sub(r"[^a-zA-Z0-9]", "-", str(Path(p))).casefold() == slug.casefold()}
        if matching == {project}:
            _unlinked(directory)
            return directory
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None


def codex_summaries():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "memories/rollout_summaries"


def sections(path, project):
    _unlinked(path)
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("来源须为普通文件")
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("来源超过 1 MiB")
    content = raw.decode("utf-8-sig")
    if path.parent == codex_summaries():
        header = next((s[5:].strip().removeprefix("\\\\?\\") for s in content.splitlines()[:8] if s.startswith("cwd: ")), "")
        if not header or not Path(header).is_absolute() or Path(header).resolve() != project:
            raise ValueError("来源项目已改变")
        content = re.sub(r"\A(?:[a-z_]+:[^\n]*\n)+", "", content)
    if set(_sensitive_labels(content)) - {"windows_absolute_path", "unix_absolute_path", "email"} or re.search(r"(?i)-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:authorization|password|api[_-]?key|access[_-]?token)\s*[:=]\s*[\"']?[^\s<>*]{6,}", content):
        raise ValueError("来源含疑似凭据")
    from project_memory_priority import block
    for created in (False,True):
        content = content.replace(block(created).decode(), "")
    content = content.partition("<!-- personal-workbench:project-connector -->")[0]
    heading, first, lines, fence = "", 1, [], ""
    for number, line in enumerate(content.splitlines(), 1):
        stripped = line.lstrip()
        marker = re.match(r"^(`{3,}|~{3,})", stripped)
        match = None if fence else re.match(r"^#{1,6}\s+(.+?)\s*$", line)
        if match:
            if any(s.strip() for s in lines):
                yield heading, first, "\n".join(lines).strip()
            heading, first, lines = match[1], number, []
        else:
            lines.append(line.rstrip())
        if marker:
            if not fence:
                fence = marker[1]
            elif stripped.startswith(fence):
                fence = ""
    if any(s.strip() for s in lines):
        yield heading, first, "\n".join(lines).strip()


def import_selected(store, selected, *, owner_sources=False):
    allowed = {s["path"]: s for s in discover(store.project)}
    external = {}
    if owner_sources:
        from first_use import user_files
        external = user_files(store.project)
        allowed.update({key: dict(client=name, path=key) for key, (name, _) in external.items()})
    if not isinstance(selected, list) or not selected or not all(isinstance(p, str) and p in allowed for p in selected):
        raise ValueError("请重新选择当前项目的记忆来源")
    result = dict(added=0, updated=0, duplicate=0, review=0, errors=[])
    # Serialize imports across desktop instances. The event stream itself is the receipt
    # and survives interruption between any two sections.
    with store.connect(write=True):
        memory = store.memory
        events = memory._load_events()
        latest, origins, headings = {}, {}, {}
        for event in events:
            payload = event.get("payload") or {}
            if event["actor"] != "workbench-import" or not payload.get("agent_sources"):
                continue
            eid = event["entry_id"]
            origins[eid] = payload["agent_sources"]
            src = origins[eid][-1]
            latest[(src["path"], src["anchor"])] = eid
            headings.setdefault(src["heading"], set()).add(eid)
        for relative in dict.fromkeys(selected):
            try:
                path = external[relative][1] if relative in external else store.project / relative
                if relative.startswith("@codex/"):
                    path = codex_summaries() / Path(relative).name
                elif relative.startswith("@claude/"):
                    directory = claude_directory(store.project)
                    if directory is None:
                        raise ValueError("Claude 项目来源已改变")
                    path = directory / Path(relative).name
                blocks = list(sections(path, store.project))
            except (OSError, ValueError) as exc:
                result["errors"].append(dict(path=relative, reason="无法读取文件或编码" if isinstance(exc, (OSError, UnicodeError)) else str(exc)))
                continue
            counts = Counter()
            for heading, line, body in blocks:
                counts[heading] += 1
                anchor = f"{heading}#{counts[heading]}"
                identity = unicodedata.normalize("NFC", heading + "\n" + body)
                eid = "agent-" + sha256(identity.encode()).hexdigest()
                key = (relative, anchor)
                previous = latest.get(key)
                if previous == eid:
                    result["duplicate"] += 1
                    continue
                source = dict(**allowed[relative], heading=heading, anchor=anchor, line=line)
                prior_sources = origins.get(eid, [])
                sources = [s for s in prior_sources if (s["path"], s["anchor"]) != key] + [source]
                payload = dict(agent_sources=sources)
                related = headings.get(heading, set()) - {eid} if heading else set()
                if previous:
                    payload["previous_import"] = previous
                if not prior_sources:
                    payload.update(title=heading or Path(relative).stem, body=body)
                    if related:
                        payload["related_imports"] = sorted(related)
                memory.append_event("workbench-import", "source" if prior_sources else "propose",
                                    "fact", payload, entry_id=eid)
                result["updated" if previous else "duplicate" if prior_sources else "added"] += 1
                result["review"] += int(not prior_sources)
                latest[key], origins[eid] = eid, sources
                headings.setdefault(heading, set()).add(eid)
    return result


def pinned_context(memory):
    """Only explicitly pinned, active project entries are sent automatically."""
    if not any(memory.events_dir.glob("*.jsonl")):
        return []
    _, entries = memory.indexed_entries(pinned=True)
    return [dict(id=e["id"], title=e["title"][:100], body=e["body"][:400]) for e in entries]
