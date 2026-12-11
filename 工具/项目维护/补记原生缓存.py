"""Match retained calls against native session evidence. Run manually for one project."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

CORE = Path(__file__).resolve().parents[2] / "应用/协作核心"
if CORE.is_dir():
    sys.path.insert(0, str(CORE))


def text_parts(content):
    if isinstance(content, str):
        return content
    return "".join(x.get("text", "") for x in content or [] if x.get("type") == "text")


def claude_messages(project, sid):
    if not re.fullmatch(r"[a-fA-F0-9-]{36}", sid):
        return []
    folder = Path.home()/".claude/projects"/re.sub(r"[^a-zA-Z0-9]", "-", str(project))
    path = folder / (sid + ".jsonl")
    if not path.is_file() or path.resolve() != path or path.stat().st_size > 32*1024*1024:
        return []
    rows=[]
    with path.open(encoding="utf8") as stream:
        for line in stream:
            row = json.loads(line)
            if row.get("sessionId") != sid or Path(row.get("cwd", "")) != project:
                continue
            typ = row.get("type")
            message = row.get("message") or {}
            if typ == "user":
                rows.append(("user", row.get("uuid"), text_parts(message.get("content")), {}))
            if typ == "assistant":
                usage = message.get("usage") or {}
                counts = {k: usage.get(native) for k,native in (
                    ("input_tokens","input_tokens"), ("output_tokens","output_tokens"),
                    ("cache_read_tokens","cache_read_input_tokens"), ("cache_write_tokens","cache_creation_input_tokens"))}
                rows.append(("assistant", message.get("id"), text_parts(message.get("content")), counts))
    return rows


def opencode_messages(project, sid):
    from opencode_observer import api_get, require_session
    require_session(project, sid)
    rows=[]
    messages=api_get("/api/session/"+sid+"/message?limit=200", project).get("data")
    if not isinstance(messages, list):
        return []
    for m in sorted(messages, key=lambda e:e["time"]["created"]):
        if m["type"]=="user":
            rows.append(("user",m["id"],m.get("text"),{}))
        elif m["type"]=="assistant":
            tokens=m.get("tokens") or {}
            cache=tokens.get("cache") or {}
            counts=dict(input_tokens=tokens.get("input"),output_tokens=tokens.get("output"),
                        cache_read_tokens=cache.get("read"),cache_write_tokens=cache.get("write"))
            rows.append(("assistant",m["id"],text_parts(m.get("content")),counts))
    return rows


def native_count(rows, prompt_digest, answer, usage):
    turns=[]
    for role, ident, text, counts in rows:
        if role=="user":
            raw = text or ""
            # CLI stdin on Windows may translate LF before the native transcript is written.
            hashes = {hashlib.sha256(version.encode()).hexdigest() for version in (raw, raw.replace("\r\n", "\n"))}
            turns.append((hashes, {}))
        elif turns and ident:
            turns[-1][1][ident]=(text,counts)
    matches=[group for hashes,group in turns if prompt_digest in hashes]
    if len(matches)!=1 or len(matches[0])!=1:
        return None
    text,counts=next(iter(matches[0].values()))
    if not text or text.strip()!=answer.strip():
        return None
    for key in ("input_tokens","output_tokens","cache_read_tokens"):
        if type(usage.get(key)) is not int or counts.get(key)!=usage[key]:
            return None
    value=counts.get("cache_write_tokens")
    return value if type(value) is int and value>=0 else None


def collect(project, apply=False):
    from call_ledger import CallLedger
    from functools import lru_cache
    from subprocess import SubprocessError
    project = Path(project).resolve(strict=True)
    store=project/".workbench-connector/v6_workbench.sqlite3"
    if not store.is_file():
        raise ValueError("项目没有工作台历史")
    ledger=CallLedger(project)
    @lru_cache(maxsize=2)
    def messages(host, sid):
        try:
            return (claude_messages if host=="claude" else opencode_messages)(project,sid)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, SubprocessError):
            return []
    confirmed={}
    with sqlite3.connect(store.as_uri()+"?mode=ro",uri=True) as local, ledger.exchange.connect() as db:
        for turn,host,sid,answer,used in local.execute("""SELECT id,host,native,answer,usage
              FROM task_dialogue_turns WHERE status='completed' AND host IN ('claude','opencode')
              AND json_extract(usage,'$.cache_write_tokens') IS NULL ORDER BY host,native,seq"""):
            cid="dialog-"+turn
            row=db.execute("SELECT metadata FROM call_records WHERE id=?",(cid,)).fetchone()
            meta=json.loads(row[0]) if row else {}
            if meta.get("agent")!=host or meta.get("usage_profile")!="v6-native-stream":
                continue
            count=native_count(messages(host,sid),meta["prompt_digest"],answer,json.loads(used))
            if count is not None:
                entries=confirmed.setdefault(host,[])
                entries.append(count)
                if apply:
                    ledger.record_dialogue_cache_write(cid, host, count)
    return {host:{"matched":len(values),"cache_write_tokens":sum(values)} for host,values in confirmed.items()}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    print(json.dumps(collect(args.project,args.apply),ensure_ascii=False))

