"""Project-owned task exchange. Controller enqueues/reviews; MCP workers claim/submit.

This is a cooperative workflow, not an OS sandbox or authenticated actor identity.
It cannot wake an Antigravity conversation or operate its model picker.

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
from pathlib import Path
import sqlite3
import uuid

from evidence import EvidenceError, build_manifest, verify_manifest


class ConnectorError(ValueError):
    pass


def text(value, limit=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ConnectorError("expected nonempty bounded text")
    return value


class Exchange:
    def __init__(self, project):
        original = Path(project).absolute()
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

    def submit(self, task_id, claim, summary):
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
        return dict(plan, **self.context_history(task_id))

    def context_history(self, task_id):
        """Read bounded audit metadata, including after a task has ended; never read sources."""
        self.get(task_id)
        with self.connect() as db:
            db.execute("BEGIN")
            loaded_total = db.execute("SELECT COUNT(*) FROM context_reads WHERE task_id=?", (task_id,)).fetchone()[0]
            loaded = [dict(row) for row in db.execute(
                "SELECT * FROM context_reads WHERE task_id=? ORDER BY rowid DESC LIMIT 20", (task_id,))]
        return dict(task_id=task_id, loaded=loaded, loaded_total=loaded_total, loaded_limit=20)

    def context_read(self, task_id, source, source_sha256, brief_sha256):
        from context_routes import load_source
        from project_brief import read_brief
        item, task_text = self._context_task(task_id)
        result = load_source(str(self.project), task_text, source,
                             source_sha256=source_sha256, brief_sha256=brief_sha256)
        if read_brief(str(self.project))["sha256"] != brief_sha256:
            raise ConnectorError("project brief changed during context read")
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


def serve(exchange, client=None):
    # Reuse the already installed official MCP SDK; no custom protocol implementation.
    from mcp.server.fastmcp import FastMCP
    from project_brief import read_brief
    server = FastMCP("personal-workbench", instructions=(
        "Use only this bound project. Claim one task, follow its goal/scope, then submit. "
        "Submission requires independent controller review. Never edit exchange storage. "
        "For relevant context, plan first, then read one routed source with pinned hashes; do not scan the project. "
        "Model switching and conversation wakeup are outside these tools."), log_level="ERROR")

    @server.tool()
    def workbench_context_plan(task_id: str) -> dict:
        """Find bounded document pointers for this task; return hashes and recent read metadata, no source bodies."""
        return exchange.context_plan(task_id)

    @server.tool()
    def workbench_context_read(task_id: str, source: str, source_sha256: str, brief_sha256: str) -> dict:
        """Read one currently routed source pinned by brief/file hashes; audit metadata only."""
        return exchange.context_read(task_id, source, source_sha256, brief_sha256)

    @server.tool()
    def workbench_project_brief() -> dict:
        """Read only the fixed project summary and hash; no full document or recursive scan."""
        return read_brief(str(exchange.project))

    @server.tool()
    def workbench_status() -> dict:
        """Get the bound project and actual connector capabilities."""
        return dict(project=str(exchange.project), tasks=exchange.list_tasks(),
                    conversation_wakeup=False, model_switch="manual", acceptance="controller_only")

    @server.tool()
    def workbench_get(task_id: str) -> dict:
        """Read one project task including goal, allowlisted files and acceptance."""
        return exchange.get(task_id)

    @server.tool()
    def workbench_claim(task_id: str, worker: str) -> dict:
        """Atomically claim a queued task; stale file baselines are refused."""
        return exchange.claim(task_id, worker)

    @server.tool()
    def workbench_submit(task_id: str, claim: str, summary: str) -> dict:
        """Submit a result with current file hashes for independent review, never accept it."""
        return exchange.submit(task_id, claim, summary)

    @server.tool()
    def workbench_memory_search(query: str = "", stage: str = "active", limit: int = 20) -> dict:
        """Search this bound project's flowing memory (FTS5 rebuildable index, isolated from shared pool)."""
        from memory_flow import MemoryFlow
        mf = MemoryFlow(str(exchange.project))
        return mf.query(stage=stage or None, q=query, limit=limit)

    @server.tool()
    def workbench_memory_propose(actor: str, kind: str, title: str, body: str, fact_time: str = "unknown") -> dict:
        """Propose a candidate memory entry into this project's event stream (never auto-activates agreements)."""
        from memory_flow import MemoryFlow
        mf = MemoryFlow(str(exchange.project))
        return mf.append_event(actor=client or actor, event_type="propose", kind=kind,
                               payload={"title": title, "body": body}, fact_time=fact_time)

    @server.tool()
    def workbench_memory_feed(reader_id: str, advance: bool = True) -> dict:
        """Pull incremental new memory events for reader_id since its last cursor."""
        from memory_flow import MemoryFlow
        mf = MemoryFlow(str(exchange.project))
        return mf.feed(reader_id=f"{client}/{reader_id}" if client else reader_id, advance=advance)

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
    bind_memory_tools(server, exchange.project, client)
    server.run(transport="stdio")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    serve_parser = commands.add_parser("serve")
    serve_parser.add_argument("--agent", help="绑定单个客户端的私有记忆分区")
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
        exchange = Exchange(args.project)
        if args.command == "serve":
            serve(exchange, args.agent)
            return
        if args.command == "ui":
            from workbench_ui import serve_ui
            serve_ui(exchange, host=args.host, port=args.port)
            return
        if args.command == "enqueue":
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
