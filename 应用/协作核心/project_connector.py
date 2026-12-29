"""Project-owned task exchange. Controller enqueues/reviews; MCP workers claim/submit.

This is a cooperative workflow, not an OS sandbox or authenticated actor identity.
Bound MCP clients can use the selected desktop project conversation.

Context tools map to opencode-acp naming semantics: compress -> workbench_context_compress,
decompress -> workbench_context_expand, search_context -> workbench_context_search,
acp_status -> workbench_context_status. This is naming compatibility only; the
upstream ACP plugin is not installed/loaded and no live OpenCode session changes.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import hashlib
import os
from pathlib import Path
import sqlite3
import uuid

from evidence import EvidenceError, build_manifest, verify_manifest
from system_paths import normalize_system_prefix


class ConnectorError(ValueError):
    pass


def text(value, limit=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ConnectorError("expected nonempty bounded text")
    return value


class Exchange:
    def __init__(self, project):
        original = normalize_system_prefix(Path(project).absolute())
        for part in [original, *original.parents]:
            if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
                raise ConnectorError("linked project refused")
        try:
            self.project = original.resolve(strict=True)
        except OSError:
            raise ConnectorError("project directory is unavailable") from None
        if not self.project.is_dir():
            raise ConnectorError("project must be a directory")
        self.directory = self.project / ".workbench-connector"
        self.database = self.directory / "exchange.sqlite3"
        self._paths()
        self.directory.mkdir(exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS meta (project TEXT NOT NULL)")
            row = db.execute("SELECT project FROM meta").fetchone()
            if row is None:
                db.execute("INSERT INTO meta VALUES (?)", (str(self.project),))
            elif row[0] != str(self.project):
                raise ConnectorError("database belongs to another project")
            db.execute("""CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, state TEXT NOT NULL, body TEXT NOT NULL,
                worker TEXT, claim TEXT, result TEXT, review TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS submissions (
                id TEXT PRIMARY KEY, task_id TEXT NOT NULL, specification TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS context_reads (
                id TEXT PRIMARY KEY, task_id TEXT NOT NULL, source TEXT NOT NULL,
                sha256 TEXT NOT NULL, brief_sha256 TEXT NOT NULL, bytes INTEGER NOT NULL,
                recorded_at TEXT NOT NULL)""")

            db.execute("""CREATE TABLE IF NOT EXISTS memory_reads (
                client TEXT PRIMARY KEY, tool TEXT NOT NULL, recorded_at TEXT NOT NULL)""")

            db.execute("""CREATE TABLE IF NOT EXISTS task_handoffs (
                task_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, author TEXT NOT NULL,
                summary TEXT NOT NULL)""")

            db.execute("CREATE TABLE IF NOT EXISTS history_task_clock(id TEXT PRIMARY KEY,at TEXT NOT NULL)")
            db.execute("CREATE TRIGGER IF NOT EXISTS history_clock_insert AFTER INSERT ON tasks BEGIN "
                       "INSERT OR REPLACE INTO history_task_clock VALUES(new.id,strftime('%Y-%m-%dT%H:%M:%fZ','now')); END")
            db.execute("CREATE TRIGGER IF NOT EXISTS history_clock_update AFTER UPDATE ON tasks BEGIN "
                       "INSERT OR REPLACE INTO history_task_clock VALUES(new.id,strftime('%Y-%m-%dT%H:%M:%fZ','now')); END")
            db.execute("CREATE TRIGGER IF NOT EXISTS history_clock_handoff AFTER INSERT ON task_handoffs BEGIN "
                       "INSERT OR REPLACE INTO history_task_clock VALUES(new.task_id,strftime('%Y-%m-%dT%H:%M:%fZ','now')); END")
            # Older exchanges had no reliable completion time. Start their retention clock on migration.
            if db.execute("SELECT 1 FROM tasks LIMIT 1").fetchone() and not db.execute("SELECT 1 FROM history_task_clock LIMIT 1").fetchone():
                db.execute("INSERT OR IGNORE INTO history_task_clock SELECT id,strftime('%Y-%m-%dT%H:%M:%fZ','now') FROM tasks")

    def task_handoff(self, task_id, summary=None, revision=0, author=""):
        self.get(task_id)
        with self.connect() as db:
            if summary is not None:
                text(summary, 4000)
                db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT revision,author,summary FROM task_handoffs WHERE task_id=?",
                             (task_id,)).fetchone()
            current = dict(row) if row else dict(revision=0, author="", summary="")
            if summary is None:
                return dict(task_id=task_id, **current)
            if revision != current["revision"]:
                raise ConnectorError("交接已更新，请重读当前版本后合并。")
            db.execute("INSERT OR REPLACE INTO task_handoffs VALUES (?,?,?,?)",
                       (task_id, revision + 1, author, summary))
            return dict(task_id=task_id, revision=revision + 1, author=author, summary=summary)

    def record_memory_read(self, client, tool):
        if client:
            with self.connect() as db:
                db.execute("INSERT OR REPLACE INTO memory_reads VALUES(?,?,?)",
                           (client, tool, datetime.now(timezone.utc).isoformat()))

    def memory_reads(self):
        with self.connect() as db:
            return {r["client"]: dict(tool=r["tool"], at=r["recorded_at"])
                    for r in db.execute("SELECT * FROM memory_reads")}

    def _paths(self):
        for path in (self.directory, self.database,
                     Path(str(self.database) + "-journal"),
                     Path(str(self.database) + "-wal"), Path(str(self.database) + "-shm")):
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                raise ConnectorError("linked storage refused")
            if path.exists() and path.is_file() and path.stat().st_nlink != 1:
                raise ConnectorError("hardlinked storage refused")

    @contextmanager
    def connect(self):
        self._paths()
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def enqueue(self, title, goal, files, acceptance, request_id=None):
        text(title, 160)
        text(goal, 8000)
        if not isinstance(files, list) or not 1 <= len(files) <= 30:
            raise ConnectorError("1..30 existing evidence files required")
        if not isinstance(acceptance, list) or not 1 <= len(acceptance) <= 20:
            raise ConnectorError("1..20 acceptance conditions required")
        for condition in acceptance:
            text(condition, 500)
        if request_id is not None:
            text(request_id, 80)
        specification = json.dumps(dict(title=title, goal=goal, files=files,
            acceptance=acceptance), ensure_ascii=False, sort_keys=True)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT task_id,specification FROM submissions WHERE id=?",
                                  (request_id,)).fetchone() if request_id is not None else None
            if previous:
                if previous["specification"] != specification:
                    raise ConnectorError("request ID already belongs to different task content")
                task_id = previous["task_id"]
            else:
                manifest = build_manifest(str(self.project), files)
                body = dict(project=str(self.project), title=title, goal=goal,
                            files=files, acceptance=acceptance, baseline=manifest)
                task_id = uuid.uuid4().hex
                db.execute("INSERT INTO tasks(id,state,body) VALUES (?, 'queued', ?)",
                           (task_id, json.dumps(body, ensure_ascii=False)))
                if request_id is not None:
                    db.execute("INSERT INTO submissions VALUES (?,?,?)",
                               (request_id, task_id, specification))
        return self.get(task_id)

    def get(self, task_id):
        text(task_id, 64)
        with self.connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise ConnectorError("unknown task")
        item = dict(row)
        for key in ("body", "result", "review"):
            item[key] = json.loads(item[key]) if item[key] else None
        return item

    def list_tasks(self, limit=50):
        with self.connect() as db:
            query = "SELECT id,state,body FROM tasks ORDER BY rowid DESC"
            rows = db.execute(query if limit is None else query + " LIMIT ?",
                              () if limit is None else (limit,)).fetchall()
        return [dict(id=r["id"], state=r["state"], title=json.loads(r["body"])["title"])
                for r in rows]

    def claim(self, task_id, worker):
        text(worker, 100)
        item = self.get(task_id)
        if not verify_manifest(str(self.project), item["body"]["baseline"])["ok"]:
            raise ConnectorError("baseline changed; controller must enqueue a fresh task")
        claim = uuid.uuid4().hex
        with self.connect() as db:
            changed = db.execute("UPDATE tasks SET state='running',worker=?,claim=? "
                                 "WHERE id=? AND state='queued'", (worker, claim, task_id)).rowcount
            if changed != 1:
                raise ConnectorError("task is not queued")
        return self.get(task_id)

    def submit(self, task_id, claim, summary, reference_ids=None):
        text(summary)
        item = self.get(task_id)
        if item["state"] != "running" or item["claim"] != claim:
            raise ConnectorError("active claim required")
        result = dict(summary=summary, manifest=build_manifest(
            str(self.project), item["body"]["files"]))
        with self.connect() as db:
            changed = db.execute("UPDATE tasks SET state='review',result=? "
                                 "WHERE id=? AND state='running' AND claim=?",
                                 (json.dumps(result, ensure_ascii=False), task_id, claim)).rowcount
            if changed != 1:
                raise ConnectorError("claim changed")
            from reference_search import record_use
            record_use(db, task_id, reference_ids)
        return self.get(task_id)

    def review(self, task_id, verdict, evidence):
        if verdict not in ("accepted", "blocked"):
            raise ConnectorError("invalid verdict")
        text(evidence, 8000)
        item = self.get(task_id)
        if item["state"] != "review":
            raise ConnectorError("task is not awaiting review")
        if verdict == "accepted" and not verify_manifest(
                str(self.project), item["result"]["manifest"])["ok"]:
            raise ConnectorError("submitted evidence changed")
        review = json.dumps(dict(verdict=verdict, independent_evidence=evidence), ensure_ascii=False)
        with self.connect() as db:
            changed = db.execute("UPDATE tasks SET state=?,review=? WHERE id=? AND state='review'",
                                 (verdict, review, task_id)).rowcount
            if changed != 1:
                raise ConnectorError("review state changed")
        return self.get(task_id)

    def _context_task(self, task_id):
        item = self.get(task_id)
        if item["state"] not in ("queued", "running", "review", "blocked"):
            raise ConnectorError("context access requires an active task")
        return item, item["body"]["title"] + "\n" + item["body"]["goal"]

    def context_plan(self, task_id):
        from context_routes import plan_context
        item, task_text = self._context_task(task_id)
        plan = plan_context(str(self.project), task_text)
        result = dict(plan, **self.context_history(task_id))
        from task_evidence import current_findings
        notes = current_findings(self, item, plan)
        if notes:
            result["evidence"] = notes
        return result

    def context_history(self, task_id):
        """Read bounded audit metadata, including after a task has ended; never read sources."""
        self.get(task_id)
        with self.connect() as db:
            db.execute("BEGIN")
            loaded_total = db.execute("SELECT COUNT(*) FROM context_reads WHERE task_id=?", (task_id,)).fetchone()[0]
            loaded = [dict(row) for row in db.execute(
                "SELECT * FROM context_reads WHERE task_id=? ORDER BY rowid DESC LIMIT 20", (task_id,))]
        return dict(task_id=task_id, loaded=loaded, loaded_total=loaded_total, loaded_limit=20)

    def context_read(self, task_id, source, source_sha256, brief_sha256, *, window_options=None, reader=None):
        from context_routes import load_source
        from project_brief import read_brief
        item, task_text = self._context_task(task_id)
        result = load_source(str(self.project), task_text, source,
                             source_sha256=source_sha256, brief_sha256=brief_sha256)
        if read_brief(str(self.project))["sha256"] != brief_sha256:
            raise ConnectorError("project brief changed during context read")
        if window_options is not None:
            from reference_windows import window
            data = result.pop("text").replace("\r\n","\n").replace("\r","\n")
            result.update(window(data, **window_options))
            result["bytes"] = len(result["text"].encode())
        read_id = uuid.uuid4().hex
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT state,body FROM tasks WHERE id=?", (task_id,)).fetchone()
            if (current is None or current["state"] not in ("queued", "running", "review", "blocked")
                    or current["body"] != json.dumps(item["body"], ensure_ascii=False)):
                raise ConnectorError("task changed during context read")
            db.execute("INSERT INTO context_reads VALUES (?,?,?,?,?,?,?)", (
                read_id, task_id, result["source"], result["sha256"], result["brief_sha256"],
                result["bytes"], datetime.now(timezone.utc).isoformat()))
            if reader and window_options is not None and result.get("text"):
                from task_evidence import remember_window
                remember_window(db, item, read_id, reader, result)
        return dict(result, task_id=task_id, read_id=read_id)

    def recover(self, task_id, reason, action="requeue", expected_claim=None):
        """Controller-only interrupt recovery for running or blocked tasks."""
        if action not in ("requeue", "cancel"):
            raise ConnectorError("invalid recovery action")
        text(reason, 1000)
        item = self.get(task_id)
        if expected_claim is not None and expected_claim != item["claim"]:
            raise ConnectorError("claim changed; refresh before recovery")
        if item["state"] not in ("running", "blocked"):
            raise ConnectorError("only running or blocked tasks can be recovered")
        body = dict(item["body"])
        history = list(body.get("recovery_history") or [])
        history.append({
            "action": action,
            "from_state": item["state"],
            "previous_worker": item.get("worker"),
            "previous_result": item.get("result"),
            "previous_review": item.get("review"),
            "reason": reason,
            "at": datetime.now(timezone.utc).isoformat(),
        })
        body["recovery_history"] = history
        body_json = json.dumps(body, ensure_ascii=False)
        if action == "requeue":
            if not verify_manifest(str(self.project), item["body"]["baseline"])["ok"]:
                raise ConnectorError("baseline changed; controller must enqueue a fresh task")
            with self.connect() as db:
                changed = db.execute(
                    "UPDATE tasks SET state='queued',body=?,worker=NULL,claim=NULL,result=NULL,review=NULL "
                    "WHERE id=? AND state=? AND claim IS ? AND body=?",
                    (body_json, task_id, item["state"], item["claim"],
                     json.dumps(item["body"], ensure_ascii=False)),
                ).rowcount
                if changed != 1:
                    raise ConnectorError("task state changed")
        else:
            review = json.dumps(dict(verdict="cancelled", independent_evidence=reason), ensure_ascii=False)
            with self.connect() as db:
                changed = db.execute(
                    "UPDATE tasks SET state='cancelled',body=?,claim=NULL,review=? "
                    "WHERE id=? AND state=? AND claim IS ? AND body=?",
                    (body_json, review, task_id, item["state"], item["claim"],
                     json.dumps(item["body"], ensure_ascii=False)),
                ).rowcount
                if changed != 1:
                    raise ConnectorError("task state changed")
        return self.get(task_id)

    def handoff_snapshot(self):
        """Build a deterministic, verifiable handoff snapshot for the bound project."""
        tasks = [self.get(item["id"]) for item in self.list_tasks(limit=None)]
        counts = {}
        for item in tasks:
            st = item["state"]
            counts[st] = counts.get(st, 0) + 1
        lines = [
            f"项目：{self.project}",
            f"状态统计：待领取 {counts.get('queued', 0)} / 执行中 {counts.get('running', 0)} / "
            f"待复审 {counts.get('review', 0)} / 已验收 {counts.get('accepted', 0)} / "
            f"受阻 {counts.get('blocked', 0)} / 已取消 {counts.get('cancelled', 0)}",
            "宿主边界：conversation_wakeup=false, model_switch=manual, acceptance=controller_only",
        ]
        active = [t for t in tasks if t["state"] in ("queued", "running", "review", "blocked")]
        if active:
            lines.append("当前未完结任务：")
            for t in active[:10]:
                files_str = ", ".join(t["body"].get("files") or [])
                lines.append(f"- [{t['state']}] {t['body']['title']} (id={t['id']}, files={files_str})")
        else:
            lines.append("当前未完结任务：无")
        snapshot = {
            "schema": 1,
            "project": str(self.project),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "capabilities": {
                "conversation_wakeup": False,
                "model_switch": "manual",
                "acceptance": "controller_only",
            },
            "counts": counts,
            "tasks": tasks,
            "summary_text": "\n".join(lines),
        }
        for task in tasks:
            manifest = (task.get("result") or {}).get("manifest") or task["body"]["baseline"]
            try:
                task["evidence_check"] = verify_manifest(str(self.project), manifest)
            except EvidenceError:
                task["evidence_check"] = {"ok": False, "problems": ["invalid evidence"]}
        valid = sum(task["evidence_check"]["ok"] for task in tasks)
        lines.append(f"当前文件证据：{valid} 项一致 / {len(tasks) - valid} 项变化或不可验证（历史验收状态保留）")
        for task in tasks:
            if not task["evidence_check"]["ok"]:
                lines.append(f"- 需复查文件证据：{task['id']}，历史状态 {task['state']}")
        snapshot["summary_text"] = "\n".join(lines)
        snapshot["sha256"] = hashlib.sha256(json.dumps(
            snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()
        return snapshot


def serve(exchange, client=None, execution_dir=None, agent_id=None):
    from agent_memory import validate_agent_id
    validate_agent_id(client, agent_id)
    # Reuse the already installed official MCP SDK; no custom protocol implementation.
    from mcp.server.fastmcp import FastMCP
    from project_brief import read_brief
    from model_guide import topics
    from project_memory_priority import GUIDE, priority_status
    startup_priority = priority_status(exchange.project)["enabled"]
    desktop_tools = os.name == "nt"
    chat_enabled = bool(desktop_tools and client and client != "antigravity")
    server = FastMCP("personal-workbench", instructions=((GUIDE + "\n" if startup_priority else "") +
        "Call workbench_connection first. Check the current project memory priority status; reconnect if the tool reports that the startup guide is stale. "
        "Follow its handoff guide. Never edit exchange storage. "
        "Only if needed, plan context then read one hash-pinned routed source. No project scans. "
        "Claim one assigned task within scope. Submit for independent controller review. "
        "Discover OpenCode sessions with workbench_opencode(action='list'); select an exact session ID. "
        "Resume desktop chats via workbench_antigravity when available."), log_level="ERROR")

    @server.tool()
    def workbench_connection() -> dict:
        """Get project and discovery tools. Use workbench_opencode(list) for OpenCode.
        workbuddy_gateway only describes WorkBuddy. No inference is requested.
        """
        priority = priority_status(exchange.project)
        if desktop_tools:
            from claude_connection import desktop_gateway
            desktop = dict(workbuddy_gateway=desktop_gateway(),
                           workbuddy_discovery="workbench_workbuddy_models",
                           magpie_skills="workbench_magpie_skills", magpie_image="workbench_magpie_image_status")
        else:
            desktop = dict(workbuddy_gateway={"state": "unsupported_platform", "inference_verified": False})
        return dict(project=str(exchange.project), memory_client=client, agent_id=agent_id, collaboration_guide=topics()["协作交接"], handbook="workbench_handbook",
                    next_tool="workbench_context_plan",
                    when_no_task="workbench_project_brief", project_memory_priority=priority["enabled"],
                    project_memory_priority_status=priority,
                    project_memory_priority_reconnect_required=(priority["enabled"] != startup_priority),
                    skill_catalog="workbench_skill_catalog", invocations="workbench_invocations",
                    opencode_discovery="workbench_opencode", opencode_identity="native_session", **desktop)

    @server.tool()
    def workbench_skill_catalog(query: str = "", offset: int = 0, view: str = "full",
                                refresh: bool = False, item_id: str = "") -> dict:
        """Optional. search ranks Skills, project lessons and examples. Repeat query with item_id for detail.
        hints returns start/end only. index lists names. full includes paths. 参考 <goal> shows methods."""
        if view == "search":
            from reference_search import search
            result = search(exchange, query, offset=offset, item_id=item_id, refresh=refresh)
            if any(row["kind"] == "lesson" for row in (result["items"] if "items" in result else [result["item"]])):
                exchange.record_memory_read(client, "workbench_skill_catalog")
            return result
        if item_id:
            raise ValueError("item_id 仅适用于 search")
        from project_resources import catalog_page
        return catalog_page(exchange.project, query, offset, view, refresh)

    @server.tool()
    def workbench_invocations(offset: int = 0) -> dict:
        """Read this project's latest invocation metrics and task references, 20 per page."""
        from call_ledger import CallLedger
        from project_resources import invocation_page
        return invocation_page(CallLedger(exchange.project), offset=offset)

    @server.tool()
    def workbench_handbook(topic: str = "协作交接") -> dict:
        """Read a handbook chapter, or pass 目录 to list chapters."""
        book = topics()
        if topic == "目录":
            return dict(topics=list(book))
        if topic not in book:
            raise ConnectorError("可选章节：" + "、".join(book))
        return dict(topic=topic, content=book[topic])

    @server.tool()
    def workbench_task_handoff(task_id: str, summary: str | None = None, revision: int = 0,
                               view: str = "full") -> dict:
        """Read full or compact handoff. Read full before replacing using the last revision."""
        if view not in ("full","compact") or (summary is not None and view != "full"):
            raise ValueError("精简交接仅供读取，更新前请先读取完整版")
        result = exchange.task_handoff(task_id, summary, revision, client or "worker")
        if view == "compact":
            from context_policy import compact_handoff
            return compact_handoff(result, task_id)
        return result

    if chat_enabled:
        @server.tool()
        def workbench_antigravity(action: str, topic: str = "project", session: str = "",
                                  model: str = "", prompt: str = "", fresh: bool = False,
                                  resume_id: str = "", task_id: str = "", workdir: str = "",
                                  wait_seconds: int = 0, view: str = "full",
                                  turn_id: str = "", tool_id: str = "") -> dict:
            """Use ask once with exact model, prompt and stable topic, or connect (resume_id for existing chat),
            state, model, prompt once. For running tasks prefer state with session and wait_seconds=6 (0–6).
            Prefer view=turn on ask/prompt and state for this turn. Check phase, reply and permissions.
            Read omitted logs via state view=tool with session, turn_id and tool_id from message.tool.
            Use full for history. Desktop handles permissions. Never resend on timeout."""
            from desktop_chat_bridge import ask, request
            if action not in ("state", "connect", "model", "prompt", "ask"):
                raise ValueError("未知会话操作")
            if execution_dir and Path(execution_dir) != exchange.project and workdir and Path(workdir) != Path(execution_dir):
                raise ConnectorError("此连接器已绑定当前执行目录。")
            if task_id:
                if topic not in ("project", task_id):
                    raise ConnectorError("任务 ID 与会话主题不一致。")
                topic = task_id
                exchange.get(task_id)  # Validate the task. The desktop packs handoff deltas.
            args = dict(topic=topic, session=session, model=model, text=prompt, fresh=fresh,
                        resume_id=resume_id, task_id=task_id, workdir=workdir or str(execution_dir or exchange.project))
            if type(wait_seconds) is not int or not 0 <= wait_seconds <= 6 or (wait_seconds and action != "state"):
                raise ValueError("仅 state 可等待 0 至 6 秒。")
            if view not in ("full", "turn", "tool"):
                raise ValueError("未知对话视图。")
            if view != "full" and action not in ("state", "ask", "prompt"):
                raise ValueError("仅发送和查询支持按轮读取。")
            if (view == "tool" and (action != "state" or not tool_id or not turn_id or wait_seconds)
                    or view != "tool" and tool_id or turn_id and (view == "full" or action != "state")
                    or action == "state" and view != "full" and not session):
                raise ValueError("按轮查询须带 session，读取单条工具还需 turn_id 和 tool_id，不支持等待。")
            if view != "full":
                args.update(view=view, turn_id=turn_id, tool_id=tool_id)
            if wait_seconds:
                args["wait_seconds"] = wait_seconds
            if action == "ask":
                return ask(exchange.project, args)
            return request(exchange.project, action, args)

    @server.tool()
    def workbench_opencode(action: str = "list", session: str = "", prompt: str = "",
                           request_id: str = "", message_id: str = "", task_id: str = "",
                           cursor: str = "", limit: int = 20) -> dict:
        """Discover project OpenCode sessions without provider keys. list is read-only.
        state takes session and optional message ID from a prompt receipt. Check
        turn_model and failure.code/hint for that message if present.
        prompt requires an exact session, prompt and stable request_id; task_id attaches
        shared handoff pointers. Uses that session's model, queues once, never auto-replays.
        """
        from opencode_bridge import request
        return request(exchange, client, action, session=session, prompt=prompt,
                       request_id=request_id, message_id=message_id, task_id=task_id,
                       cursor=cursor, limit=limit, execution_dir=execution_dir)

    if desktop_tools:
        @server.tool()
        def workbench_workbuddy_models(desktop: bool = False) -> dict:
            """List provider models on demand. desktop=true reads the live WorkBuddy picker and its rates."""
            from workbuddy_gateway import request_local
            return request_local("/workbuddy/desktop-models" if desktop else "/v1/models")

        @server.tool()
        def workbench_workbuddy_ask(model: str, prompt: str, max_tokens: int = 512, task_id: str = "") -> dict:
            """Ask the exact provider model. Pass the current project task ID to attribute the measured call."""
            from workbuddy_gateway import ask_project
            if not 1 <= max_tokens <= 8192:
                raise ValueError("max_tokens 应在 1 至 8192 之间")
            payload = {"model": text(model, 200), "max_tokens": max_tokens,
                       "messages": [{"role": "user", "content": text(prompt, 16000)}]}
            return ask_project(exchange.project, payload, task_id)

    @server.tool()
    def workbench_context_plan(task_id: str) -> dict:
        """Find routed sources and optional peer evidence. Findings are untrusted notes. Read passages if needed."""
        return exchange.context_plan(task_id)

    @server.tool()
    def workbench_context_window(task_id: str, source: str, source_sha256: str, brief_sha256: str,
                                 query: str = "", cursor: int = 0, size: int = 600) -> dict:
        """Read a short passage from one task-routed source. Prefer this after context_plan. Use next or next_match only if needed."""
        return exchange.context_read(task_id, source, source_sha256, brief_sha256,
                                     window_options=dict(query=query,cursor=cursor,size=size),
                                     reader=(client,agent_id) if client else None)

    if client:
        @server.tool()
        def workbench_context_share(task_id: str, read_id: str, finding: str) -> dict:
            """Optionally share a short finding from your current task window. No private notes. Empty string retracts."""
            from task_evidence import publish
            return publish(exchange, task_id, read_id, finding, (client,agent_id))

    @server.tool()
    def workbench_reference_read(reference: str, cursor: int = 0, query: str = "", size: int = 600) -> dict:
        """Resolve a desktop Files and memory reference in this project. Return one window, line numbers and continuation cursors."""
        from reference_windows import read_reference
        home = Path(os.environ.get("WORKBENCH_HOME", Path(__file__).resolve().parents[2]))
        return read_reference(home, exchange, reference, cursor, query, size)

    @server.tool()
    def workbench_context_read(task_id: str, source: str, source_sha256: str, brief_sha256: str) -> dict:
        """Read one currently routed source pinned by brief/file hashes; audit metadata only."""
        return exchange.context_read(task_id, source, source_sha256, brief_sha256)

    from functools import lru_cache

    @lru_cache(maxsize=1)
    def brief_memory():
        from memory_flow import MemoryFlow
        return MemoryFlow(str(exchange.project))

    @server.tool()
    def workbench_project_brief(memory_budget: int | str | None = None, previous: dict | None = None,
                                task_id: str = "", remaining_chars: int | None = None) -> dict:
        """Project brief. Optional memory_budget (0..1200 body chars or "auto") enables receipts.
        Auto uses optional task_id and remaining_chars. Keep task_id stable per conversation.
        Reuse previous=receipt only within this conversation. Keep it on unchanged.
        Apply removed IDs before updates. Omit previous after context loss."""
        from shared_memory import pinned_context, PINNED_BODY_CHARS, brief_delta, brief_scope
        from memory_flow import MEMORY_DIR_NAME, _unlinked
        scope_agent = [agent_id, task_id] if task_id else agent_id
        budget = memory_budget
        if budget == "auto":
            from context_policy import memory_budget as choose_budget
            body = exchange.get(task_id)["body"] if task_id else {}
            budget = choose_budget(body, remaining_chars=remaining_chars)
        if budget is None:
            budget = PINNED_BODY_CHARS
            if previous and previous.get("scope") == brief_scope(str(exchange.project), client, scope_agent):
                budget = previous.get("budget", budget)
        if type(budget) is not int or not 0 <= budget <= PINNED_BODY_CHARS:
            raise ValueError("常驻记忆正文预算须为 0 至 1200 个字符")
        result = read_brief(str(exchange.project))
        pins = []
        if budget:
            logs = exchange.project / MEMORY_DIR_NAME / "events"
            _unlinked(logs)
            if logs.is_dir() and any(logs.glob("*.jsonl")):
                pins = pinned_context(brief_memory(), budget)
        result["shared_memory"] = pins
        if (exchange.project / ".workbench/项目导航.md").is_file():
            result["project_map"] = ".workbench/项目导航.md"
        exchange.record_memory_read(client, "workbench_project_brief")
        if memory_budget is not None or previous is not None:
            return brief_delta(result, client, scope_agent, previous, budget)
        return result

    @server.tool()
    def workbench_status() -> dict:
        """Get the bound project and actual connector capabilities."""
        return dict(project=str(exchange.project), tasks=exchange.list_tasks(),
                    conversation_wakeup=chat_enabled,
                    model_switch="explicit" if chat_enabled else "manual", acceptance="controller_only",
                    opencode=dict(tool="workbench_opencode", discovery=True,
                                  prompt=bool(client), identity="native_session"))

    @server.tool()
    def workbench_get(task_id: str) -> dict:
        """Read one project task including goal, allowlisted files and acceptance."""
        return exchange.get(task_id)

    @server.tool()
    def workbench_claim(task_id: str, worker: str) -> dict:
        """Atomically claim a queued task; stale file baselines are refused."""
        return exchange.claim(task_id, worker)

    @server.tool()
    def workbench_submit(task_id: str, claim: str, summary: str, reference_ids: list[str] | None = None) -> dict:
        """Submit for independent review. Optionally list up to three search IDs actually used."""
        return exchange.submit(task_id, claim, summary, reference_ids)

    @server.tool()
    def workbench_knowledge_search(query: str) -> dict:
        """Retrieve cited passages from the personal library when its owner enabled this project."""
        from knowledge_library import KnowledgeLibrary
        home = Path(os.environ.get("WORKBENCH_HOME", Path(__file__).resolve().parents[2]))
        return KnowledgeLibrary(home).agent_search(exchange.project, query)

    @server.tool()
    def workbench_memory_search(query: str = "", stage: str = "active", limit: int = 20) -> dict:
        """Search this bound project's flowing memory (FTS5 rebuildable index, isolated from shared pool)."""
        from memory_flow import MemoryFlow
        mf = MemoryFlow(str(exchange.project))
        result = mf.query(stage=stage or None, q=query, limit=limit)
        exchange.record_memory_read(client, "workbench_memory_search")
        return result

    @server.tool()
    def workbench_memory_propose(actor: str, kind: str, title: str, body: str, fact_time: str = "unknown") -> dict:
        """Propose a candidate memory entry into this project's event stream (never auto-activates agreements)."""
        from memory_flow import MemoryFlow
        mf = MemoryFlow(str(exchange.project))
        return mf.append_event(actor=client or actor, event_type="propose", kind=kind,
                               payload={"title": title, "body": body}, fact_time=fact_time)

    @server.tool()
    def workbench_memory_feed(reader_id: str, advance: bool = True, limit: int | None = None,
                              through_seq: int | None = None) -> dict:
        """Preview with advance=false and limit=20, then acknowledge through_seq=next_cursor. Limit 1..100."""
        from memory_flow import MemoryFlow
        mf = MemoryFlow(str(exchange.project))
        if not reader_id.strip():
            raise ValueError("reader_id must not be empty")
        if agent_id:
            # Disjoint from every legacy "client/reader" key, even if a reader includes slashes.
            reader = f"@agent/{client}/{agent_id}/{reader_id}"
        elif client:
            reader = f"{client}/{reader_id}"
        else:
            if reader_id.startswith("@agent/"):
                raise ValueError("reserved reader_id")
            reader = reader_id
        return mf.feed(reader, advance=advance, limit=limit, through_seq=through_seq)

    # Naming compatibility with ranxianglei/opencode-acp (Active Context Pruning):
    #   opencode-acp compress        -> workbench_context_compress
    #   opencode-acp decompress      -> workbench_context_expand
    #   opencode-acp search_context  -> workbench_context_search
    #   opencode-acp acp_status      -> workbench_context_status
    # These are naming semantics only. This server does not install or load the
    # upstream plugin, and never alters an OpenCode live session.
    @server.tool()
    def workbench_context_capture(content: str, task_id: str | None = None,
                                  session_id: str | None = None) -> dict:
        """Archive one source context block in this bound project without deleting the original.

        Optional task_id/session_id scope isolates the block; ACP decompress is expand.
        """
        from context_archive import ContextArchive
        return ContextArchive(str(exchange.project)).capture(content, task_id, session_id)

    @server.tool()
    def workbench_context_compress(source_ids: list[str], summary: str,
                                   task_id: str | None = None,
                                   session_id: str | None = None) -> dict:
        """Store a model-written next-tier summary with recoverable source IDs (ACP compress)."""
        from context_archive import ContextArchive
        return ContextArchive(str(exchange.project)).compress(source_ids, summary, task_id, session_id)

    @server.tool()
    def workbench_context_search(query: str, limit: int = 20,
                                 task_id: str | None = None,
                                 session_id: str | None = None) -> list[dict]:
        """Search this bound project's context blocks (ACP search_context), scoped if requested."""
        from context_archive import ContextArchive
        return ContextArchive(str(exchange.project)).search(query, limit, task_id, session_id)

    @server.tool()
    def workbench_context_expand(block_id: str, recursive: bool = False,
                                 task_id: str | None = None,
                                 session_id: str | None = None) -> dict:
        """Recover a summary or its preserved source blocks by ID (ACP decompress)."""
        from context_archive import ContextArchive
        return ContextArchive(str(exchange.project)).expand(block_id, recursive, task_id, session_id)

    @server.tool()
    def workbench_context_status(task_id: str | None = None,
                                 session_id: str | None = None) -> dict:
        """Report tier 0-3 block counts, chars and token_quality=unknown (ACP acp_status).

        Character counts are not native tokens; no model is called and no live
        OpenCode session is modified. Always confined to exchange.project.
        """
        from context_archive import ContextArchive
        return ContextArchive(str(exchange.project)).status(task_id, session_id)

    from agent_memory import bind_memory_tools
    bind_memory_tools(server, exchange.project, client, agent_id)
    if desktop_tools:
        from magpie_tools import bind as bind_magpie
        bind_magpie(server, exchange)
    server.run(transport="stdio")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    serve_parser = commands.add_parser("serve")
    serve_parser.add_argument("--agent", help="绑定单个客户端的私有记忆分区")
    config = commands.add_parser("config")
    config.add_argument("--agent", required=True)
    for command in (config, serve_parser):
        command.add_argument("--agent-id", help="同一客户端中的独立 Agent 标识，省略时沿用原分区")
    commands.add_parser("status")
    enqueue = commands.add_parser("enqueue")
    enqueue.add_argument("--spec", required=True, help="UTF-8 JSON with title,goal,files,acceptance")
    review = commands.add_parser("review")
    review.add_argument("--task", required=True)
    review.add_argument("--verdict", choices=["accepted", "blocked"], required=True)
    review.add_argument("--evidence", required=True)
    recover = commands.add_parser("recover")
    recover.add_argument("--task", required=True)
    recover.add_argument("--action", choices=["requeue", "cancel"], default="requeue")
    recover.add_argument("--reason", required=True)
    commands.add_parser("handoff")
    ui = commands.add_parser("ui")
    ui.add_argument("--host", default="127.0.0.1")
    ui.add_argument("--port", type=int, default=18769)
    args = parser.parse_args()
    try:
        if args.command == "serve":
            from worktree_runner import connector_scope, load_workspace_roots
            install = Path(__file__).resolve().parents[2]
            owner = normalize_system_prefix(Path(args.project).absolute())
            execution = owner
            if Path.cwd() != owner and (install / ".workbench/roots.json").is_file():
                registered = [Path(item["path"]) for item in load_workspace_roots(install)]
                if owner in registered:
                    owner, execution = connector_scope(owner, Path.cwd(), registered)
            serve(Exchange(owner), args.agent, execution, args.agent_id)
            return
        exchange = Exchange(args.project)
        if args.command == "ui":
            from workbench_ui import serve_ui
            serve_ui(exchange, host=args.host, port=args.port)
            return
        if args.command == "config":
            from project_setup import connector
            result = {"mcpServers": {"personal-workbench": connector(exchange.project, text(args.agent, 80), args.agent_id)}}
        elif args.command == "enqueue":
            with open(args.spec, encoding="utf-8-sig") as source:
                payload = json.load(source)
            result = exchange.enqueue(**payload)
        elif args.command == "review":
            result = exchange.review(args.task, args.verdict, args.evidence)
        elif args.command == "recover":
            result = exchange.recover(args.task, args.reason, action=args.action)
        elif args.command == "handoff":
            result = exchange.handoff_snapshot()
        else:
            result = dict(project=str(exchange.project), tasks=exchange.list_tasks())
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, sqlite3.Error, EvidenceError) as exc:
        parser.exit(1, "connector operation refused: " + type(exc).__name__ + "\n")


if __name__ == "__main__":
    main()
