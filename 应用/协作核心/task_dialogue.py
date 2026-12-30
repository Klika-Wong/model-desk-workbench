"""Project-local, durable native dialogue receipts. Only completed turns advance context."""
import codecs
import hashlib
import json
import re
import threading
import time
import uuid
from pathlib import Path

from shared_memory import pinned_context
from context_policy import TaskBlocks, first_context, handoff_delta, progress_delta
from dialogue_steps import DialogueSteps

SCHEMA = """CREATE TABLE IF NOT EXISTS task_dialogue_turns(
    seq INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, task TEXT NOT NULL, host TEXT NOT NULL,
    role TEXT NOT NULL, model TEXT NOT NULL, scope TEXT NOT NULL, native TEXT NOT NULL,
    status TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL, receipt TEXT NOT NULL,
    changed TEXT NOT NULL, first_ms INTEGER, duration_ms INTEGER, usage TEXT NOT NULL, context_metrics TEXT)"""

def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",",":"))

CHAT_HOSTS = ("codex", "claude", "gemini", "opencode", "workbuddy", "antigravity")


def _is_readonly_scope(scope):
    if not isinstance(scope, str):
        return False
    low = scope.lower()
    return (low.startswith(("read-only", "read_only", "readonly"))
            or '"read-only"' in low or '"read_only"' in low)


def shared_progress(store, spec, host, *, include_ledger=True):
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
    if include_ledger and (spec.get("body") or {}).get("files"):
        from ledger_route import ledger_binding
        from ledger_signals import pending_handoff, task_topic
        info = ledger_binding(store.project, host)
        if info:
            pending = pending_handoff(info["key"], task_topic(spec["id"]), host, role=info["role"])
            if pending:
                progress["pending_handoff"] = pending
    return progress


def task_context(store, task, host="codex", *, context_mode="auto", usage=None, restricted=False, conn_id=""):
    exchange = store.ledger.exchange
    spec = exchange.get(task)
    body = spec.get("body", {})
    blocks = TaskBlocks(body, context_mode, usage)
    blocks["task"] = encode({k:body.get(k) for k in ("title","goal","files","acceptance")})
    progress = shared_progress(store, spec, host, include_ledger=(context_mode != "no_memory" and not restricted))
    # The state is deliberately independent of a potentially older handoff.
    blocks["progress"] = encode(progress)
    handoff = exchange.task_handoff(task)
    if handoff.get("summary"):
        blocks["handoff"] = encode({k:handoff[k] for k in ("revision","author","summary")})
    if context_mode == "no_memory":
        return blocks
    from ledger_route import route_parts
    parts = route_parts(store.project, host, task, restricted=restricted,
                        files=body.get("files"), conn_id=conn_id)
    if parts:
        blocks["ledger-route"] = parts["full"]
        blocks.ledger_parts = parts
    for entry in pinned_context(store.memory):
        blocks["memory/"+entry["id"]] = encode(entry)
    return blocks

def rows(store, task, host):
    with store.connect() as db:
        db.execute("ATTACH DATABASE ? AS calls", (str(store.ledger.exchange.database),))
        values=db.execute("""SELECT t.id,role,model,native,status,question,answer,changed,first_ms,duration_ms,
            coalesce(t.actual_model,'') AS actual_model,t.steps,
            json_patch(t.usage,coalesce(s.usage,'{}')) AS usage
            FROM task_dialogue_turns t LEFT JOIN calls.native_usage_supplements s ON s.call_id='dialog-' || t.id
            WHERE task=? AND host=? ORDER BY seq DESC LIMIT 60""",(task,host)).fetchall()
    return _format_turns(reversed(values), host)


def _format_turns(values, host):
    turns = [dict(dict(r),changed=json.loads(r["changed"]),usage=json.loads(r["usage"])) for r in values]
    for turn in turns:
        snapshot = json.loads(turn["steps"] or "{}")
        turn["steps"] = snapshot.get("items", [])
        turn["steps_omitted"] = snapshot.get("omitted", False)
        if turn["status"] != "pending":
            for step in turn["steps"]:
                if step["status"] == "running":
                    step["status"] = "unknown"
        if host == "gemini":
            turn["model_source"] = "native_session" if turn["actual_model"] else "request_only"
        else:
            turn.pop("actual_model")
    return turns


ANSWER_CHARS = 16384
_CURSORS = {"before": "<", "after": ">", "since": ">="}
_HISTORY_KEYS = {"limit", "answer_offset", "turn_id", *_CURSORS}


def _integer(value, name, low, high):
    if isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]{0,15}", value):
        number = int(value)
        if low <= number <= high:
            return number
    raise ValueError(f"对话历史参数 {name} 超出范围或格式无效")


def _answer_part(db, seq, offset, encoding):
    # SQLite substr(TEXT, ...) materializes the entire value and stops at NUL.
    # Decode only bounded slices of the stored TEXT, including split UTF-8 sequences.
    decoder = codecs.getincrementaldecoder(encoding)()
    remaining, needed, parts = offset, ANSWER_CHARS + 1, []
    with db.blobopen("task_dialogue_turns", "answer", seq, readonly=True) as source:
        while needed and source.tell() < len(source) and offset < len(source):
            chunk = source.read(min(65536, (remaining + needed) * 4))
            text = decoder.decode(chunk, final=source.tell() == len(source))
            if remaining >= len(text):
                remaining -= len(text)
                continue
            segment = text[remaining:remaining + needed]
            parts.append(segment)
            needed -= len(segment)
            remaining = 0
    if offset and not parts:
        raise ValueError("答复偏移超出范围")
    part = "".join(parts)[:ANSWER_CHARS]
    return dict(answer=part, answer_offset=offset + len(part), answer_more=needed == 0)


def dialogue_history(store, task, host, query):
    """Project-checked GET only. The absence of paging options preserves legacy callers."""
    if host not in CHAT_HOSTS or not isinstance(task, str) or not task:
        raise ValueError("对话任务或宿主无效")
    keys = _HISTORY_KEYS.intersection(query)
    if not keys:
        return dict(turns=rows(store, task, host))
    if keys & {"turn_id", "answer_offset"}:
        turn_id = query.get("turn_id")
        if (keys != {"turn_id", "answer_offset"} or not isinstance(turn_id, str)
                or not turn_id.strip() or len(turn_id) > 256):
            raise ValueError("请单独提供轮次和答复偏移")
        offset = _integer(query["answer_offset"], "answer_offset", 0, 1_000_000_000)
        with store._task_snapshot() as db:
            row = db.execute("""SELECT seq FROM task_dialogue_turns
                               WHERE task=? AND host=? AND id=?""",
                             (task, host, turn_id)).fetchone()
            if row is None:
                raise KeyError("当前任务下没有该轮对话")
            return _answer_part(db, row[0], offset, db.execute("PRAGMA encoding").fetchone()[0])

    limit = _integer(query.get("limit", "12"), "limit", 1, 30)
    cursors = keys.intersection(_CURSORS)
    if len(cursors) > 1:
        raise ValueError("一次只能提供一个对话游标")
    cursor = next(iter(cursors), None)
    reverse = cursor not in ("since", "after")
    direction = "DESC" if reverse else "ASC"
    predicate = ""
    args = [task, host]
    if cursor:
        predicate = " AND seq " + _CURSORS[cursor] + " ?"
        args.append(_integer(query[cursor], cursor, 1, 2**53 - 1))
    # Seek only numeric keys, including one lookahead. Fetch data for at most
    # limit rows in the same snapshot. A deleted cursor still acts as a boundary.
    with store._task_snapshot() as db:
        ids = [r[0] for r in db.execute(
            "SELECT seq FROM task_dialogue_turns WHERE task=? AND host=?" + predicate
            + " ORDER BY seq " + direction + " LIMIT ?", (*args, limit + 1))]
        if not ids:
            return dict(turns=[], has_more=False)
        selected = ids[:limit]
        placeholders = ",".join("?" for _ in selected)
        db.execute("ATTACH DATABASE ? AS calls", (str(store.ledger.exchange.database),))
        values = db.execute(f"""SELECT t.seq,t.id,t.role,t.model,t.native,t.status,t.question,
            t.changed,t.first_ms,t.duration_ms,
            coalesce(t.actual_model,'') AS actual_model,t.steps,
            json_patch(t.usage,coalesce(s.usage,'{{}}')) AS usage
            FROM task_dialogue_turns t LEFT JOIN calls.native_usage_supplements s ON s.call_id='dialog-' || t.id
            WHERE t.seq IN ({placeholders}) AND t.task=? AND t.host=? ORDER BY t.seq ASC""",
            (*selected, task, host)).fetchall()
        turns = _format_turns(values, host)
        encoding = db.execute("PRAGMA encoding").fetchone()[0]
        for turn in turns:
            turn.update(_answer_part(db, turn["seq"], 0, encoding))
    return dict(turns=turns, has_more=len(ids) > limit)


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
    def __init__(self, store, task, host, model, text, blocks, *, scope="", role="chat", native="", ident=None, submission=None, prior_stage=""):
        self.started=time.monotonic()
        self.store,self.id=store,ident or uuid.uuid4().hex
        self.dispatched=False
        self.first_ms=None
        self.answer=""
        self.steps = DialogueSteps(host)
        self.report = None
        self.ledger_ref = ""
        self._ledger_turn = None
        self.activity = dict(turn=self.id, project=str(store.project), topic=task, host=host, model=model,
                             task_title=str(getattr(blocks, "body", {}).get("title") or "")[:120], started=time.time())
        track_ledger = isinstance(blocks, dict) and "ledger-route" in blocks and not _is_readonly_scope(scope)
        declared_files = None
        ledger_info = None
        is_stage = (role == "implement")
        if track_ledger:
            if isinstance(blocks, TaskBlocks):
                declared_files = blocks.body.get("files")
            else:
                try:
                    declared_files = (store.ledger.exchange.get(task).get("body") or {}).get("files")
                except Exception:
                    declared_files = None
            if declared_files:
                from ledger_route import ledger_binding
                from ledger_signals import turn_ref
                ledger_info = ledger_binding(store.project, host, stage=is_stage)
                if ledger_info:
                    self.ledger_ref = turn_ref(self.id)
        with store.connect(write=True) as db:
            prev=db.execute("SELECT status,native,receipt,model,scope,context_metrics FROM task_dialogue_turns WHERE task=? AND host=? AND role=? AND status != 'not_sent' ORDER BY seq DESC LIMIT 1",(task,host,role)).fetchone()
            if prior_stage and not prev and not native and is_stage and host=="codex" and scope:
                from stage_flow import prior_turn
                prev=prior_turn(db,task,prior_stage,model,scope,blocks)
            if prev and prev["status"] in ("pending","unknown"):
                raise ValueError("上一轮仍在运行或结果未知，请先核对原生会话。")
            if prev and prev["model"]==model and prev["scope"]==scope and prev['native'] and native and prev["native"]!=native:
                # An explicitly selected new native chat must receive a full bootstrap.
                prev=None
            reusable=prev and prev["status"] in ("completed", "reconciled") and prev["native"] and prev["model"]==model and prev["scope"]==scope
            self.native=native or (prev["native"] if reusable else "")
            old=json.loads(prev["receipt"]) if reusable and prev["status"]=="completed" else {}
            source, metrics = blocks, None
            ledger_parts = getattr(source, "ledger_parts", None) if "ledger-route" in source else None
            prior_meta = None
            if old and prev["context_metrics"]:
                try:
                    loaded = json.loads(prev["context_metrics"])
                    if isinstance(loaded, dict):
                        prior_meta = loaded
                except ValueError:
                    pass
            prior_ledger = prior_meta.get("ledger_base") if prior_meta else None
            ledger_identity_changed = bool(
                ledger_parts and (not isinstance(prior_ledger, dict)
                                  or prior_ledger.get("static_fp") != ledger_parts["static_fp"])
            )
            if isinstance(source, TaskBlocks):
                previous = prior_meta if (old and "progress" in old and not ledger_identity_changed) else None
                blocks, metrics = source.prepare(task, text, encode, previous if isinstance(previous,dict) else None)
            cached = blocks is None
            if cached:
                blocks = {"progress": source["progress"]}
            current = {}
            for k, v in blocks.items():
                raw = (ledger_parts["static_fp"] + "\0" + v) if (k == "ledger-route" and ledger_parts) else v
                current[k] = hashlib.sha256(raw.encode()).hexdigest()
            self.delta={k:v for k,v in blocks.items() if old.get(k)!=current[k]}
            if cached:
                current = {**old, **current}
            self.removed=sorted(old.keys()-current.keys())
            resync = reusable and prev["status"] == "reconciled"
            wire = self.delta
            if ledger_parts and not resync:
                from ledger_route import ledger_route_delta
                wire = ledger_route_delta(ledger_parts, wire, prior_ledger)
            if metrics is not None and host == "codex":
                wire = handoff_delta(source, wire, old, previous, metrics, cached, encode)
                wire = progress_delta(source, wire, old, previous, metrics, encode, text)
            deduped = False
            if (metrics is not None and host == "codex" and role == "chat"
                    and not self.native and not resync and not self.removed):
                initial = first_context(source, wire, encode)
                deduped = initial is not wire
                wire = initial
            attachment, prepend = render_attachment(host, wire, self.removed, resync)
            body_text = f"{text}\n[交接关联编号: {self.ledger_ref}]" if self.ledger_ref else text
            self.prompt = attachment+body_text if prepend else body_text+attachment
            self.long_handoff = bool(metrics and metrics.get("handoff_base"))
            saved_metrics = metrics
            if metrics is not None:
                sent = len(attachment.encode())
                reference = metrics.get("reference_bytes", sent)
                if not cached and (deduped or source != self.delta or self.removed):
                    reference = len(render_attachment(host, source, [], resync)[0].encode())
                if resync:
                    # Resync instructions apply only once. Invalidate the fast path.
                    metrics.pop("source", None)
                metrics.update(sent_bytes=sent, reference_bytes=reference, reused=len(current)-len(self.delta),
                               shortened=metrics["shortened"] and "handoff" in self.delta)
                if ledger_parts and not resync:
                    metrics["ledger_base"] = ledger_parts["base"]
            elif ledger_parts and not resync:
                saved_metrics = {"ledger_base": ledger_parts["base"]}
            db.execute("INSERT INTO task_dialogue_turns(id,task,host,role,model,scope,native,status,question,answer,receipt,changed,usage,context_metrics) VALUES(?,?,?,?,?,?,?,'pending',?,'',?,?,'{}',?)",
                (self.id,task,host,role,model,scope,self.native,text,encode(current),encode(list(self.delta)+self.removed),
                 encode(saved_metrics) if saved_metrics is not None else None))
            if submission:
                # Bind to the pending turn in the same transaction, before dispatch.
                if _prior_submission(db, submission) is not None:
                    raise ValueError("该请求已经完成，请读取已有回执。")
                db.execute("""INSERT INTO dialogue_submissions(id,fingerprint,turn_id) VALUES(?,?,?)
                    ON CONFLICT(id) DO UPDATE SET turn_id=excluded.turn_id""", (*submission,self.id))
        if ledger_info and declared_files:
            from ledger_signals import begin_turn, declared_snapshot, task_topic
            begin_turn(ledger_info["key"], task_topic(task, stage=is_stage), host, self.id,
                       declared_snapshot(store.project, declared_files),
                       role=ledger_info["role"], ref=self.ledger_ref)
            self._ledger_turn = (ledger_info["key"], host, ledger_info["role"], is_stage, list(declared_files))

    def bind(self, native):
        if not isinstance(native,str) or not re.fullmatch(r"[\w-]{1,180}",native):
            raise ValueError("原生会话标识无效")
        if self.native and self.native!=native:
            raise ValueError("宿主返回了不同的原生会话，需核对本轮结果")
        self.native=native
        with self.store.connect(write=True) as db:
            db.execute("UPDATE task_dialogue_turns SET native=? WHERE id=?",(native,self.id))

    def publish(self, status):
        if self.report:
            self.report(dict(self.activity, status=status, ended=None if status=="running" else time.time(),
                             steps=[dict(step) for step in self.steps.items.values()], omitted=self.steps.omitted))

    def observe_tool(self, event):
        if self.steps.observe(event):
            payload = encode(dict(items=list(self.steps.items.values()), omitted=self.steps.omitted))
            with self.store.connect(write=True) as db:
                db.execute("UPDATE task_dialogue_turns SET steps=? WHERE id=? AND status='pending'", (payload,self.id))
            self.publish("running")

    def visible(self, text):
        if text and self.first_ms is None:
            self.first_ms=round((time.monotonic()-self.started)*1000)
            with self.store.connect(write=True) as db:
                db.execute("UPDATE task_dialogue_turns SET first_ms=?,answer=? WHERE id=?",(self.first_ms,text,self.id))
        self.answer+=text

    def finish(self,status,usage=None,*,actual_model=None):
        duration=round((time.monotonic()-self.started)*1000)
        with self.store.connect(write=True) as db:
            db.execute("UPDATE task_dialogue_turns SET status=?,answer=?,duration_ms=?,usage=?,actual_model=? "
                       "WHERE id=? AND status='pending'",(status,self.answer,duration,encode(usage or {}),actual_model,self.id))
        if self._ledger_turn:
            from ledger_route import ledger_binding
            from ledger_signals import cancel_turn, declared_snapshot, finish_turn
            lkey, lhost, lrole, is_stage, lfiles = self._ledger_turn
            self._ledger_turn = None
            if status in ("not_sent", "unavailable", "cancelled", "canceled", "aborted"):
                cancel_turn(lkey, self.id)
            else:
                info = ledger_binding(self.store.project, lhost, stage=is_stage)
                if not info or (info["key"], info["role"]) != (lkey, lrole):
                    cancel_turn(lkey, self.id)
                else:
                    finish_turn(lkey, self.id, declared_snapshot(self.store.project, lfiles))
        self.publish(status)

def _check_idle_antigravity(store, task, ident):
    """Verify a restored, idle ACP session before reconciling a lost local turn."""
    from desktop_chat_bridge import request
    history = [r for r in rows(store, task, "antigravity")
               if r["role"] == "chat" and r["status"] != "not_sent"]
    last = history[-1] if history else None
    if (not last or not ident or last["id"] != ident or not last["native"]
            or last["status"] not in ("pending", "unknown")):
        raise ValueError("轮次已变化，请刷新后核对。")
    state = request(store.project, "state", dict(task_id=task, topic=task,
                    workdir=str(store.project), session=last["native"]))
    messages = state.get("messages") or []
    user = next((m for m in reversed(messages) if m.get("role") == "user"), {})
    if (not state.get("ok") or state.get("phase") != "ready" or state.get("permissions")
            or state.get("activity") or state.get("error")
            or state.get("project") != str(store.project) or state.get("topic") != task
            or state.get("session") != last["native"] or state.get("model") != last["model"]
            or not (user.get("text") or "").startswith("[workbench-turn=" + ident + "]")
            or any(m.get("status") in ("pending", "running") for m in messages[messages.index(user)+1:])):
        raise ValueError("反重力原生会话尚未确认空闲或轮次不符。")


def _submission(data, host):
    sid = data.get("submission_id")
    if sid is None:
        return None
    if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", sid):
        raise ValueError("提交标识无效")
    body = [data.get("task_id"),host,data.get("model"),data.get("text"),data.get("context_mode","auto")]
    return sid, hashlib.sha256(encode(body).encode()).hexdigest()


def _prior_submission(db, submission):
    sid, fingerprint = submission
    row = db.execute("""SELECT s.fingerprint,s.turn_id,t.status,t.host,t.model,t.actual_model
        FROM dialogue_submissions s LEFT JOIN task_dialogue_turns t ON t.id=s.turn_id
        WHERE s.id=?""", (sid,)).fetchone()
    if row is None:
        return None
    if row["fingerprint"] != fingerprint:
        raise ValueError("同一提交标识不能更换任务、宿主、型号、消息或上下文模式。")
    if row["status"] == "not_sent":
        return None
    if row["status"] != "completed":
        raise ValueError("该提交已有记录，请先核对原生会话，不能重复派发。")
    if row["host"] == "gemini":
        return dict(turn_id=row["turn_id"], requested_model=row["model"],
                    actual_model=row["actual_model"] or "",
                    model_source="native_session" if row["actual_model"] else "request_only")
    return dict(turn_id=row["turn_id"],actual_model=row["actual_model"] or row["model"])


def native_chat(store, data, cancel, *, report=None):
    from checkpoints import CheckpointError, _writer_lock
    host = data.get("host", "codex")
    recover_agy = host == "antigravity" and data.get("action") == "reconcile"
    if not recover_agy and host not in ("codex", "opencode", "workbuddy", "claude", "gemini"):
        raise ValueError("不支持的任务对话宿主")
    task = data.get("task_id")
    key = hashlib.sha256(encode([task, host]).encode()).hexdigest()
    try:
        with _writer_lock(str(store.directory / ("dialogue-" + key))):
            if data.get("action") == "reconcile":
                if recover_agy:
                    _check_idle_antigravity(store, task, data.get("turn_id"))
                with store.connect(write=True) as db:
                    updated = db.execute("""UPDATE task_dialogue_turns SET status='reconciled'
                        WHERE id=? AND status IN ('pending','unknown') AND seq=(
                        SELECT MAX(seq) FROM task_dialogue_turns
                        WHERE task=? AND host=? AND role='chat' AND status!='not_sent')""",
                        (data.get("turn_id"), task, host)).rowcount
                    if updated != 1:
                        raise ValueError("轮次已变化，请刷新后核对。")
                try:
                    files = (store.ledger.exchange.get(task).get("body") or {}).get("files")
                    if files:
                        import mcp_center
                        from ledger_route import ledger_binding
                        from ledger_signals import cancel_turn, declared_snapshot, finish_turn
                        lkey = mcp_center.scope(store.project)
                        if ledger_binding(store.project, host):
                            finish_turn(lkey, data.get("turn_id"), declared_snapshot(store.project, files))
                        else:
                            cancel_turn(lkey, data.get("turn_id"))
                except Exception:
                    pass
                return dict(turn_id=data["turn_id"], status="reconciled")
            submission = _submission(data,host)
            if submission:
                with store.connect() as db:
                    replay = _prior_submission(db,submission)
                if replay is not None:
                    return replay
            return _send_chat(store, data, cancel, report, submission=submission)
    except CheckpointError as exc:
        raise ValueError("本轮仍在执行，请等原生会话结束后核对。") from exc


def _send_chat(store,data,cancel,report=None,*,submission=None):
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
        turn=Turn(store,task,host,model,text,blocks,scope=scope,submission=submission)
        cid="dialog-"+turn.id
        store.ledger.begin(cid,dict(task_id=task,phase="plan",attempt=1,agent=host,model=model,usage_profile="v6-native-stream",record_origin="instrumented",prompt_digest=hashlib.sha256(turn.prompt.encode()).hexdigest()))
    turn.report = report
    turn.publish("running")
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
            if host == "codex" and turn.long_handoff:
                selection = dict(selection, long_handoff=True)
            result=StreamingExecutor()(selection,store.project,turn.prompt,emit,cancel,read_only=True,
                on_native_session=binding,resume_id=turn.native,prepared_context=True,
                on_dispatch=lambda: setattr(turn,"dispatched",True), on_tool=turn.observe_tool,
                mcp_project=store.project, project_chat=True)
        if host == "codex" and (result.get("cli_status") or {}).get("invocation") == "rejected":
            turn.answer = ""
        ok=result.get("ok") and bool(turn.native and turn.answer.strip())
        usage=result.get("usage") or {}
        actual = result.get("actual_model") if ok and host == "gemini" and result.get("model_source") == "native_session" else None
        turn.finish("completed" if ok else "unavailable" if result.get("unavailable") else "unknown", usage,
                    actual_model=actual if host=="gemini" else result.get("actual_model"))
    except Exception:
        turn.finish("unknown" if turn.dispatched else "not_sent")
        store.ledger.finish(cid,"interrupted",round((time.monotonic()-turn.started)*1000),[])
        raise
    duration=round((time.monotonic()-turn.started)*1000)
    obs=[dict(id=cid+":"+key,metric=key,value=usage.get(key),quality="actual" if usage.get(key) is not None else "unknown",source=host+"-native") for key in TOKEN_FIELDS]
    store.ledger.finish(cid,"completed" if ok else "failed",duration,obs)
    if not ok and host=="codex" and result.get("retry_stalled"):
        from codex_retry import STALL
        raise ValueError(STALL)
    if not ok and result.get("unavailable"): raise ValueError(result["unavailable"])
    if not ok: raise ValueError(f"{host} 未确认成功完成本轮，请核对原生执行记录。")
    if host == "gemini":
        return dict(turn_id=turn.id, requested_model=model, actual_model=actual or "",
                    model_source="native_session" if actual else "request_only")
    return dict(turn_id=turn.id,actual_model=result.get("actual_model") or model)

