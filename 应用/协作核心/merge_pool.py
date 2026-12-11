"""Build a public-pool merge from reviewed project memories, with no inference."""
from collections import defaultdict
from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3
import unicodedata

from agent_memory import pool_directories
from pool_import import (_parse_entry_file, _sensitive_labels, _unlinked, _validated_pool_root,
                         _walk_entry_files, export_to_pool)

def normalized(text):
    # Code indentation, negation, case and numeric values can all change meaning.
    return unicodedata.normalize("NFC", text.replace("\r\n","\n").replace("\r","\n")).strip("\n")

def fingerprint(kind, title, body):
    import json
    value = json.dumps([kind,normalized(title),normalized(body)],ensure_ascii=False)
    return hashlib.sha256(value.encode()).hexdigest()

def plan(entries, pool):
    groups, titles, existing = {}, defaultdict(set), set()
    blocked = pending = 0
    if pool.exists():
        root = _validated_pool_root(pool)
        for path in _walk_entry_files(root):
            item = _parse_entry_file(path,path.relative_to(root))
            key = fingerprint(item["kind"],item["title"],item["body"])
            existing.add(key)
            titles[normalized(item["title"])].add(key)
    for entry in entries:
        payload = entry.get("payload") or {}
        if entry.get("scope")=="private" or payload.get("private_source") or entry.get("pool_source"):
            continue
        sources = payload.get("agent_sources") or []
        sources = [s for s in sources if isinstance(s,dict) and isinstance(s.get("path"),str) and
                   not s["path"].startswith(("@user/","@custom/"))]
        if not sources:
            continue
        if entry["stage"]!="active":
            pending += int(entry["stage"] in ("candidate","needs_review"))
            continue
        kind,title,body = (entry[k] for k in ("kind","title","body"))
        if not body or _sensitive_labels(title,body):
            blocked += 1
            continue
        key = fingerprint(kind,title,body)
        group = groups.setdefault(key,dict(id=key,title=title,body=body,kind=kind,clients=set(),entries=set()))
        group["entries"].add(entry["id"])
        group["clients"].update(s["client"] for s in sources if isinstance(s,dict) and isinstance(s.get("client"),str))
        titles[normalized(title)].add(key)
    items=[]
    for key,row in sorted(groups.items(),key=lambda kv:(kv[1]["title"],kv[0])):
        state="exists" if key in existing else "conflict" if len(titles[normalized(row["title"])])>1 or (pool/("merge-"+key+".json")).exists() else "ready"
        items.append(dict(**{k:v for k,v in row.items() if k not in ("clients","entries")},clients=sorted(row["clients"]),entries=sorted(row["entries"]),state=state))
    return dict(items=items,blocked=blocked,pending=pending)

def merge(store, ids=None):
    pool = pool_directories(store.project)["public"]
    if ids is None:
        from harness_source_review import source_review
        entries = store.memory.indexed_entries()[1]
        result = plan(entries, pool)
        result["review"] = source_review(store.project, entries)
        return result
    if not isinstance(ids,list) or not ids or not all(isinstance(i,str) and len(i)==64 for i in ids):
        raise ValueError("请选择预览中的记忆")
    root=_validated_pool_root(pool,create=True)
    lock=root/".merge-lock.sqlite"
    for suffix in ("","-journal","-wal","-shm"):
        _unlinked(Path(str(lock)+suffix))
    with closing(sqlite3.connect(lock,timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        result=plan(store.memory.indexed_entries()[1],pool)
        current={i["id"]:i for i in result["items"]}
        if any(i not in current or current[i]["state"]=="conflict" for i in ids):
            raise ValueError("合并预览已变化，请刷新后再选择")
        written=0
        for key in dict.fromkeys(ids):
            item=current[key]
            if item["state"]=="exists":
                continue
            export_to_pool(dict(item,id="merge-"+key,harness_sources=item["clients"]),pool,"")
            written+=1
        return dict(written=written,existing=len(set(ids))-written)

