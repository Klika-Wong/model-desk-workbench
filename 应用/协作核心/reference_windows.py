"""Versioned on-demand reads for explicitly referenced workspace items."""
import hashlib
import json
import os
from pathlib import Path
import stat
import re
from types import SimpleNamespace

import evidence
from knowledge_git import allowed, check_content
from knowledge_library import KnowledgeLibrary
from memory_flow import MemoryFlow
from project_connector import Exchange
from v6_store import safe_relative
from workspace_catalog import locations, visible_dir

MAX_FILE_BYTES = 4 * 1024 * 1024
DEFAULT_WINDOW = 600
MAX_WINDOW = 1200


def window(text, cursor=0, query="", size=DEFAULT_WINDOW):
    size, cursor = int(size), int(cursor)
    if not 1 <= size <= MAX_WINDOW or not 0 <= cursor <= len(text):
        raise ValueError("窗口位置或长度无效")
    if not isinstance(query, str) or len(query) > 160:
        raise ValueError("关键词最长 160 个字符")
    match = re.compile(re.escape(query), re.IGNORECASE).search(text, cursor) if query else None
    if query and not match:
        return dict(found=False, text="", next=None)
    start = max(0, match.start() - (size-min(size,len(query)))//2) if match else cursor
    end = min(len(text), start+size)
    # Cursor counts Unicode code points, lines are one-based.
    return dict(found=True, text=text[start:end], start=start, end=end,
                line=1+text.count("\n",0,start), last_line=1+text.count("\n",0,max(start,end-1)),
                previous=max(0,start-size) if start else None, next=end if end<len(text) else None,
                next_match=match.end() if match and match.end()<len(text) else None)


def document(home, project, args, *, for_agent):
    source, relative = args["source"], args["relative"]
    if source == "memory":
        entry = MemoryFlow(project).desktop_view("detail", entry_id=relative)["entry"]
        text = entry["text"]
        label = entry["title"][:160]
        identity = [str(project),source,relative,label,entry["stage"],entry["updated_at"]]
    else:
        library = KnowledgeLibrary(home)
        roots, all_md = locations(home, SimpleNamespace(project=project), library)
        if source not in roots:
            raise ValueError("引用来源已卸载")
        root = roots[source][1]
        relative = evidence._normalize_relative(relative)
        evidence._validate_rel(relative)
        path = safe_relative(root,relative)
        if not all(visible_dir(p) for p in Path(relative).parts[:-1]):
            raise ValueError("此目录不支持文件引用")
        vault = roots["library"][1]
        if path.is_relative_to(vault):
            if source != "library" or not allowed(path.relative_to(vault).as_posix(),all_md):
                raise ValueError("请从个人知识库引用已收录的文件")
            if for_agent:
                with library.database() as db:
                    if str(project) not in library.settings(db).get("projects",[]):
                        raise PermissionError("请先在个人知识库设置中允许当前项目检索")
        elif source == "library":
            raise ValueError("知识库位置已变更")
        if not path.is_file():
            raise ValueError("文件已移动或删除")
        with path.open("rb") as stream:
            st = os.fstat(stream.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1 or st.st_size > MAX_FILE_BYTES:
                raise ValueError("仅支持 4 MiB 以内的普通文本文件")
            raw = stream.read(MAX_FILE_BYTES+1)
        if len(raw)>MAX_FILE_BYTES:
            raise ValueError("文件超过窗口读取上限")
        evidence._sniff_bytes(relative,raw)
        text = raw.decode("utf-8-sig").replace("\r\n","\n").replace("\r","\n")
        if re.search(r"(?im)^\s*agent_read:\s*forbidden\s*$",text):
            raise PermissionError("此文件标记为人类专属")
        label = path.name
        identity = [str(project),str(path),source,relative]
    if for_agent:
        check_content(label,text.encode("utf-8"))
    version = hashlib.sha256(json.dumps(identity,ensure_ascii=False).encode()+b"\0"+text.encode()).hexdigest()
    if args.get("version") and version != args["version"]:
        raise ValueError("原文已更新，请刷新并重新引用")
    return label,version,text


def preview(home, project, args, *, share=False):
    label, version, text = document(home,project,args,for_agent=share)
    if share:
        if args.get("version") != version:
            raise ValueError("请先预览当前版本")
        cursor=int(args.get("cursor",0))
        window(text,cursor)
        exchange=Exchange(project)
        with exchange.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS window_refs(id TEXT PRIMARY KEY, source TEXT, relative TEXT, version TEXT)")
            db.execute("INSERT OR IGNORE INTO window_refs VALUES(?,?,?,?)",
                       (version,args["source"],args["relative"],version))
        return dict(reference=version,cursor=cursor)
    return dict(window(text,args.get("cursor",0),args.get("query",""),args.get("size",DEFAULT_WINDOW)),
                title=label,version=version)


def read_reference(home, exchange, reference, cursor=0, query="", size=DEFAULT_WINDOW):
    if not re.fullmatch("[0-9a-f]{64}",reference):
        raise ValueError("无效引用")
    with exchange.connect() as db:
        exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='window_refs'").fetchone()
        row=db.execute("SELECT source,relative,version FROM window_refs WHERE id=?",(reference,)).fetchone() if exists else None
    if row is None:
        raise ValueError("当前项目未登记此引用")
    label,version,text=document(home,exchange.project,dict(row),for_agent=True)
    return dict(window(text,cursor,query,size),title=label,reference=version)
