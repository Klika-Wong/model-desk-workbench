"""Project-local, durable native dialogue receipts. Only completed turns advance context."""
import hashlib
import json
import re
import threading
import time
import uuid
from pathlib import Path

from shared_memory import pinned_context
from context_policy import TaskBlocks

SCHEMA = """CREATE TABLE IF NOT EXISTS task_dialogue_turns(
    seq INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, task TEXT NOT NULL, host TEXT NOT NULL,
    role TEXT NOT NULL, model TEXT NOT NULL, scope TEXT NOT NULL, native TEXT NOT NULL,
    status TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL, receipt TEXT NOT NULL,
    changed TEXT NOT NULL, first_ms INTEGER, duration_ms INTEGER, usage TEXT NOT NULL, context_metrics TEXT)"""

def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",",":"))

CHAT_HOSTS = ("codex", "claude", "gemini", "opencode", "workbuddy", "antigravity")


def shared_progress(store, spec, host):
    """Only project-visible task records and receipts. Never copy native chat text."""
    state = spec["state"]
    progress = {"state": state}
    if state in ("review", "accepted", "blocked"):
        for section, field in (("result", "summary"), ("review", "independent_evidence")):
            value = (spec.get(section) or {}).get(field)
            if isinstance(value, str) and value:
                progress[field] = value[:600]
                if len(value) > 600:
                    progress[field + "_truncated"] = True
    # One indexed lookup per other host. A pending or unknown turn is not a result.
    previous = []
    with store.connect() as db:
        for peer in CHAT_HOSTS:
            if peer == host:
                continue
            row = db.execute("""SELECT seq,status FROM task_dialogue_turns
                WHERE task=? AND host=? AND role='chat' AND status!='not_sent'
                ORDER BY seq DESC LIMIT 1""", (spec["id"],peer)).fetchone()
            if row and row["status"] in ("completed","pending","unknown","reconciled"):
                previous.append(dict(host=peer, seq=row["seq"], status=row["status"]))
    if previous:
        progress["other_hosts"] = sorted(previous, key=lambda r:r["seq"], reverse=True)
    return progress


def task_context(store, task, host="codex", *, context_mode="auto", usage=None):
    exchange = store.ledger.exchange
    spec = exchange.get(task)
    body = spec.get("body", {})
    blocks = TaskBlocks(body, context_mode, usage)
    blocks["task"] = encode({k:body.get(k) for k in ("title","goal","files","acceptance")})
    progress = shared_progress(store, spec, host)
    # The state is deliberately independent of a potentially older handoff.
    blocks["progress"] = encode(progress)
    handoff = exchange.task_handoff(task)
    if handoff.get("summary"):
        blocks["handoff"] = encode({k:handoff[k] for k in ("revision","author","summary")})
    if context_mode == "no_memory":
        return blocks
    for entry in pinned_context(store.memory):
        blocks["memory/"+entry["id"]] = encode(entry)
    return blocks

def rows(store, task, host):
    with store.connect() as db:
        db.execute("ATTACH DATABASE ? AS calls", (str(store.ledger.exchange.database),))
        values=db.execute("""SELECT t.id,role,model,native,status,question,answer,changed,first_ms,duration_ms,
            json_patch(t.usage,coalesce(s.usage,'{}')) AS usage
            FROM task_dialogue_turns t LEFT JOIN calls.native_usage_supplements s ON s.call_id='dialog-' || t.id
            WHERE task=? AND host=? ORDER BY seq DESC LIMIT 60""",(task,host)).fetchall()
    return [dict(dict(r),changed=json.loads(r["changed"]),usage=json.loads(r["usage"])) for r in reversed(values)]

def render_attachment(host, updated, removed, resync):
    if not updated and not removed:
        return "", False
    context = "[工作台上下文变化]\n"+encode({"updated":updated,"removed":removed})
    if "progress" in updated:
        context += "\n任务状态以 progress.state 为准，提交摘要不等于验收。其他宿主 pending/unknown 请先核对，勿重复执行。"
    if removed:
        context += "\nremoved 中的旧内容已退出本轮上下文，请停止沿用；有冲突时核对当前有效版本。"
    if resync:
        context += "\n本次重新同步，历史上下文以当前清单为准，未列出的旧常驻记忆不再沿用。"
    if host in ("workbuddy","opencode","claude","gemini"):
        return context+"\n\n[当前用户消息]\n", True
    return "\n\n"+context, False


class Turn:
    def __init__(self, store, task, host, model, text, blocks, *, scope="", role="chat", native="", ident=None):
        self.started=time.monotonic()
        self.store,self.id=store,ident or uuid.uuid4().hex
        self.dispatched=False
        self.first_ms=None
        self.answer=""
        with store.connect(write=True) as db:
            prev=db.execute("SELECT status,native,receipt,model,scope,context_metrics FROM task_dialogue_turns WHERE task=? AND host=? AND role=? AND status != 'not_sent' ORDER BY seq DESC LIMIT 1",(task,host,role)).fetchone()
            if prev and prev["status"] in ("pending","unknown"):
                raise ValueError("上一轮仍在运行或结果未知，请先核对原生会话。")
            if prev and prev["model"]==model and prev["scope"]==scope and prev['native'] and native and prev["native"]!=native:
                # An explicitly selected new native chat must receive a full bootstrap.
                prev=None
            reusable=prev and prev["status"] in ("completed", "reconciled") and prev["native"] and prev["model"]==model and prev["scope"]==scope
            self.native=native or (prev["native"] if reusable else "")
            old=json.loads(prev["receipt"]) if reusable and prev["status"]=="completed" else {}
            source, metrics = blocks, None
            if isinstance(source, TaskBlocks):
                previous = None
                if old and "progress" in old and prev["context_metrics"]:
                    try:
                        previous = json.loads(prev["context_metrics"])
                    except ValueError:
                        pass
                blocks, metrics = source.prepare(task, text, encode, previous if isinstance(previous,dict) else None)
            cached = blocks is None
            if cached:
                blocks = {"progress": source["progress"]}
            current={k:hashlib.sha256(v.encode()).hexdigest() for k,v in blocks.items()}
            self.delta={k:v for k,v in blocks.items() if old.get(k)!=current[k]}
            if cached:
                current = {**old, **current}
            self.removed=sorted(old.keys()-current.keys())
            resync = reusable and prev["status"] == "reconciled"
            attachment, prepend = render_attachment(host, self.delta, self.removed, resync)
            self.prompt = attachment+text if prepend else text+attachment
            if metrics is not None:
                sent = len(attachment.encode())
                reference = metrics.get("reference_bytes", sent)
                if not cached and (source != self.delta or self.removed):
                    reference = len(render_attachment(host, source, [], resync)[0].encode())
                if resync:
                    # Resync instructions apply only once. Invalidate the fast path.
                    metrics.pop("source", None)
                metrics.update(sent_bytes=sent, reference_bytes=reference, reused=len(current)-len(self.delta),
                               shortened=metrics["shortened"] and "handoff" in self.delta)
            db.execute("INSERT INTO task_dialogue_turns(id,task,host,role,model,scope,native,status,question,answer,receipt,changed,usage,context_metrics) VALUES(?,?,?,?,?,?,?,'pending',?,'',?,?,'{}',?)",
                (self.id,task,host,role,model,scope,self.native,text,encode(current),encode(list(self.delta)+self.removed),
                 encode(metrics) if metrics is not None else None))

    def bind(self, native):
        if not isinstance(native,str) or not re.fullmatch(r"[\w-]{1,180}",native):
            raise ValueError("原生会话标识无效")
        if self.native and self.native!=native:
            raise ValueError("宿主返回了不同的原生会话，需核对本轮结果")
        self.native=native
        with self.store.connect(write=True) as db:
            db.execute("UPDATE task_dialogue_turns SET native=? WHERE id=?",(native,self.id))

    def visible(self, text):
        if text and self.first_ms is None:
            self.first_ms=round((time.monotonic()-self.started)*1000)
            with self.store.connect(write=True) as db:
                db.execute("UPDATE task_dialogue_turns SET first_ms=?,answer=? WHERE id=?",(self.first_ms,text,self.id))
        self.answer+=text

    def finish(self,status,usage=None):
        duration=round((time.monotonic()-self.started)*1000)
        with self.store.connect(write=True) as db:
            db.execute("UPDATE task_dialogue_turns SET status=?,answer=?,duration_ms=?,usage=? WHERE id=? AND status='pending'",(status,self.answer,duration,encode(usage or {}),self.id))

def native_chat(store, data, cancel):
    from checkpoints import CheckpointError, _writer_lock
    host = data.get("host", "codex")
    if host not in ("codex", "opencode", "workbuddy", "claude", "gemini"):
        raise ValueError("不支持的任务对话宿主")
    task = data.get("task_id")
    key = hashlib.sha256(encode([task, host]).encode()).hexdigest()
    try:
        with _writer_lock(str(store.directory / ("dialogue-" + key))):
            if data.get("action") == "reconcile":
                with store.connect(write=True) as db:
                    updated = db.execute("""UPDATE task_dialogue_turns SET status='reconciled'
                        WHERE id=? AND status IN ('pending','unknown') AND seq=(
                        SELECT MAX(seq) FROM task_dialogue_turns
                        WHERE task=? AND host=? AND role='chat' AND status!='not_sent')""",
                        (data.get("turn_id"), task, host)).rowcount
                    if updated != 1:
                        raise ValueError("轮次已变化，请刷新后核对。")
                return dict(turn_id=data["turn_id"], status="reconciled")
            return _send_chat(store, data, cancel)
    except CheckpointError as exc:
        raise ValueError("本轮仍在执行，请等原生会话结束后核对。") from exc


def _send_chat(store,data,cancel):
    host=data.get("host","codex")
    if host not in ("codex","opencode","workbuddy","claude","gemini"):
        raise ValueError("不支持的任务对话宿主")
    from v6_runner import StreamingExecutor, TOKEN_FIELDS
    task=data.get("task_id")
    text=data.get("text")
    if not isinstance(text,str) or not text.strip() or len(text)>16000:
        raise ValueError("请输入本轮消息（最多 16000 字符）")
    blocks=task_context(store,task,host,context_mode=data.get("context_mode","auto"))
    model=data.get("model")
    card=next((e for e in store._entries() if e["host"]==host and e["model"]==model and e.get("enabled") and e.get("account_ref","default")=="default"), {})
    effort=card.get("default_effort","medium") if host != "codex" else "medium"
    selection=dict(host=host,model=model,effort=effort,account_ref="default")
    from project_memory_priority import GUIDE,enabled
    if enabled(store.project): blocks["memory-route"]=GUIDE
    hosts = store.hosts()
    with store.pool_guard():
        gate=store.gate_with_hosts(hosts, **selection)
        if not gate["allow"]: raise ValueError(gate["reason"])
        from harness_keys import session_scope
        key_scope = session_scope(host, model)
        if host in ("gemini", "claude"):
            selection["key_scope"] = key_scope
        scope = "read-only/default" + key_scope
        if host=="workbuddy":
            scope += "/" + str(Path(store.cards.get_workbuddy_config()["profile"]).resolve())
        turn=Turn(store,task,host,model,text,blocks,scope=scope)
        cid="dialog-"+turn.id
        store.ledger.begin(cid,dict(task_id=task,phase="plan",attempt=1,agent=host,model=model,usage_profile="v6-native-stream",record_origin="instrumented",prompt_digest=hashlib.sha256(turn.prompt.encode()).hexdigest()))
    def binding(sid):
        turn.bind(sid)
        store.set_value("native_owner:"+sid,cid)
    def emit(stream,chunk):
        if stream=="stdout":turn.visible(chunk)
    try:
        if host=="workbuddy":
            from native_workbuddy_dialogue import run
            result=run(store,selection,turn,cancel)
        else:
            result=StreamingExecutor()(selection,store.project,turn.prompt,emit,cancel,read_only=True,
                on_native_session=binding,resume_id=turn.native,prepared_context=True,
                on_dispatch=lambda: setattr(turn,"dispatched",True))
        ok=result.get("ok") and bool(turn.native and turn.answer.strip())
        usage=result.get("usage") or {}
        turn.finish("completed" if ok else "unavailable" if result.get("unavailable") else "unknown", usage)
    except Exception:
        turn.finish("unknown" if turn.dispatched else "not_sent")
        store.ledger.finish(cid,"interrupted",round((time.monotonic()-turn.started)*1000),[])
        raise
    duration=round((time.monotonic()-turn.started)*1000)
    obs=[dict(id=cid+":"+key,metric=key,value=usage.get(key),quality="actual" if usage.get(key) is not None else "unknown",source=host+"-native") for key in TOKEN_FIELDS]
    store.ledger.finish(cid,"completed" if ok else "failed",duration,obs)
    if not ok and result.get("unavailable"): raise ValueError(result["unavailable"])
    if not ok: raise ValueError(f"{host} 未确认成功完成本轮，请核对原生执行记录。")
    if host == "gemini":
        return dict(turn_id=turn.id, requested_model=model, actual_model=result.get("actual_model", ""),
                    model_source=result.get("model_source", "request_only"))
    return dict(turn_id=turn.id,actual_model=result.get("actual_model") or model)

