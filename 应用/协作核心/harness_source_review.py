"""Read-only comparison of native project notes and registered reference guides."""
from collections import defaultdict
from pathlib import Path
import json
import re

from merge_pool import fingerprint, normalized
from memory_flow import _unlinked
from pool_import import _sensitive_labels
from shared_memory import LOCATIONS, claude_directory, codex_summaries, discover, sections


def source_review(project, entries):
    files, repeated, titles, references = [], defaultdict(list), defaultdict(set), defaultdict(set)
    seen = set()

    def compare(client, name, title, body, row):
        if _sensitive_labels(title, body):
            row["skipped"] += 1
            return
        key = fingerprint("fact", title, body)
        origin = (name, client)
        if origin not in repeated[key]:
            repeated[key].append(origin)
        titles[normalized(title)].add(key)
        row["count"] += 1

    def read_file(client, name, path, scope, base):
        if path in seen:
            return
        seen.add(path)
        row = dict(client=client, path=name, scope=scope, count=0, skipped=0)
        files.append(row)
        if scope == "private":
            return
        try:
            for heading, _, body in sections(path, project):
                if not heading and body.startswith("---\n"):
                    body = re.sub(r"\A---\n.*?\n---(?:\n|$)", "", body, count=1, flags=re.S).strip()
                if not body:
                    continue
                compare(client, name, heading or path.stem, body, row)
                if (path.name != "AGENTS.md" and (base / "AGENTS.md").is_file()
                        and re.search(r"(?:@AGENTS\.md\b|`AGENTS\.md`)", body)):
                    references[str((base / "AGENTS.md").relative_to(project).as_posix())].add(name)
        except (OSError, ValueError):
            row["skipped"] += 1

    for s in discover(project):
        name = s["path"]
        if name.startswith("@claude/"):
            directory = claude_directory(project)
            if not directory:
                continue
            path = directory / Path(name).name
        elif name.startswith("@codex/"):
            path = codex_summaries() / Path(name).name
        else:
            path = project / name
        read_file(s["client"], name, path, "project", project)

    catalog = project / "desktop/memory-sources.json"
    if catalog.is_file():
        _unlinked(catalog)
        for item in json.loads(catalog.read_text(encoding="utf-8-sig")).get("sources", []):
            if item.get("kind") != "memory" or not item.get("path"):
                continue
            base = project / item["path"]
            _unlinked(base)
            base = base.resolve()
            if base == project or not base.is_relative_to(project) or not base.is_dir():
                continue
            for client, pattern in LOCATIONS:
                for path in sorted(base.glob(pattern)):
                    relative = path.relative_to(base)
                    private = any((p/".git").exists() for p in path.parents if p != base and p.is_relative_to(base))
                    read_file(client, (base.relative_to(project)/relative).as_posix(), path,
                              "private" if private else "reference", base)
            codex_guide = base/"Codex-全局注意事项.md"
            if codex_guide.is_file():
                read_file("Codex", codex_guide.relative_to(project).as_posix(), codex_guide, "reference", base)

    for entry in entries:
        if (entry.get("scope") == "private" or entry.get("stage") != "active"
                or (entry.get("payload") or {}).get("private_source")
                or (entry.get("payload") or {}).get("agent_sources") or entry.get("pool_source")):
            continue
        row = next((f for f in files if f["scope"] == "workbench"), None)
        if row is None:
            row = dict(client="工作台", path=".workbench-memory/", scope="workbench", count=0, skipped=0)
            files.append(row)
        compare("工作台", row["path"], entry["title"], entry["body"], row)

    duplicates, conflicts = [], []
    for title, keys in sorted(titles.items()):
        variants = [sorted(name for name, _ in repeated[key]) for key in sorted(keys)]
        for names in variants:
            if len(names) > 1:
                duplicates.append(dict(title=title, files=names))
        if len(variants) > 1:
            conflicts.append(dict(title=title, variants=variants))
    return dict(files=files, duplicates=duplicates, conflicts=conflicts,
                references=[dict(target=k, files=sorted(v)) for k, v in sorted(references.items())])

