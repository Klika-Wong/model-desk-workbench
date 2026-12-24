"""Metadata-only directory for the desktop workspace."""
import os
from pathlib import Path

import evidence
import workspace_hub
from knowledge_git import allowed
from memory_flow import _unlinked
from v6_store import safe_relative

GROUPS = {
    "文档": ".md .txt .rst .doc .docx .pdf .ppt .pptx .odt .html",
    "表格与数据": ".csv .tsv .xlsx .xls .json .jsonl .yaml .yml .parquet",
    "图片与影音": ".png .jpg .jpeg .gif .webp .svg .mp3 .wav .mp4 .mov",
    "压缩包": ".zip .7z .tar .gz",
    "代码": ".py .js .ts .tsx .jsx .css .ps1 .sh .go .rs .java .c .cpp .sql .toml",
}
TYPES = {ext: group for group, extensions in GROUPS.items() for ext in extensions.split()}
EXCLUDED = evidence._FORBIDDEN_DIRS | workspace_hub.IGNORED | {"dist", "build", "target", "coverage", "site-packages"}


def visible_dir(name):
    return not name.startswith(".") and name.casefold() not in EXCLUDED


def category(path):
    name = path.name.casefold()
    if (name.startswith(".") or name in evidence._FORBIDDEN_FILES or name.endswith(evidence._SENSITIVE_SUFFIXES)
            or any(marker in name for marker in evidence._SENSITIVE_SUBSTRINGS)):
        return None
    return TYPES.get(path.suffix.lower())


def locations(home, store, library):
    with library.database() as db:
        settings = library.settings(db)
    roots = {"project": ("当前项目", store.project), "library": ("个人知识库", Path(settings["folder"]))}
    for source in workspace_hub.sources(home, store.project):
        if source["mounted"]:
            roots[source["id"]] = (source["name"], Path(source["path"]))
    return roots, settings.get("allMarkdown", False)


def files(home, store, library, query):
    roots, all_md = locations(home, store, library)
    words = str(query.get("q", "")).casefold().split()
    group = query.get("group")
    scope = query.get("source")
    rows, unavailable = [], []
    # Nested roots are owned by the most specific source. Prefer the library on equal paths.
    owners = {root: key for key, (_, root) in roots.items()}
    owners[roots["project"][1]] = "project"
    library_root = roots["library"][1]
    for key, (label, root) in roots.items():
        if scope and scope != key or key != "library" and owners[root] != key:
            continue
        try:
            _unlinked(root)
        except (OSError, ValueError):
            unavailable.append(label)
            continue
        if not root.is_dir():
            if key != "library":
                unavailable.append(label)
            continue
        def onerror(_):
            if label not in unavailable:
                unavailable.append(label)
        for folder, dirs, names in os.walk(root, onerror=onerror):
            parent = Path(folder)
            dirs[:] = [d for d in dirs if visible_dir(d) and not (parent/d).is_symlink()
                       and not (parent/d).is_junction() and (parent/d) not in owners]
            if key == "library" and not all_md:
                dirs[:] = [d for d in dirs if parent == root and d in {"条目", "附件"}]
            for name in names:
                path = parent/name
                kind = category(path)
                if not kind or group and kind != group:
                    continue
                rel = path.relative_to(root).as_posix()
                in_library = path.is_relative_to(library_root) and allowed(path.relative_to(library_root).as_posix(), all_md)
                if (key == "library") != in_library:
                    continue
                if not all(w in (label + " " + rel).casefold() for w in words):
                    continue
                try:
                    if path.is_symlink() or path.is_junction() or not path.is_file():
                        continue
                    stamp = path.stat().st_mtime
                except OSError:
                    onerror(None)
                    continue
                rows.append(dict(name=name, path=str(path), relative=rel, source=key, label=label, group=kind, modified=stamp,
                                 window=path.suffix.lower() in evidence._TEXT_EXTS))
    rows.sort(key=lambda row: (-row["modified"], row["path"].casefold()))
    offset = min(max(0, int(query.get("offset", 0))), max(0, (len(rows)-1)//50*50))
    return dict(rows=rows[offset:offset+50], total=len(rows), offset=offset, unavailable=unavailable,
                sources=[dict(id=k, label=v[0]) for k,v in roots.items()])


def reveal(home, store, library, args):
    roots, all_md = locations(home, store, library)
    key = args.get("source")
    if key not in roots:
        raise ValueError("来源已变更，请刷新目录")
    root = roots[key][1]
    path = safe_relative(root, args.get("relative", ""))
    relative = path.relative_to(root)
    if (str(path) != args.get("path") or not path.is_file() or not category(path)
            or not all(visible_dir(p) for p in relative.parts[:-1])
            or key == "library" and not allowed(relative.as_posix(), all_md)):
        raise ValueError("文件位置已变更，请刷新目录")
    os.startfile(str(path.parent))
    return {}
