"""Local loopback HTTP server for the Personal Workbench UI.

Serves static files from 工作台新界面/ and exposes project-bound read/recover
endpoints backed by Exchange. Never binds beyond 127.0.0.1 and never fabricates
conversation wakeup or model switching capabilities.
"""
from __future__ import annotations

from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from evidence import EvidenceError
from call_ledger import CallLedger
from project_brief import read_brief


class WorkbenchUIHandler(SimpleHTTPRequestHandler):
    """Serves static UI assets and /api/workbench/* JSON endpoints."""

    def __init__(self, *args, exchange, directory: str, **kwargs):
        self.exchange = exchange
        super().__init__(*args, directory=directory, **kwargs)

    def log_message(self, format, *args):
        # Keep stdout clean for CLI callers; errors still surface via HTTP status.
        return

    def _send_json(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _local_request(self):
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if host not in allowed or (origin is not None and origin != "http://" + host):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "same-origin loopback request required"})
            return False
        return True

    def do_GET(self):
        if not self._local_request():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/api/workbench/calendar":
            from ledger_calendar import build_calendar
            try:
                query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                if set(query) != {"start", "end"} or any(len(v) != 1 for v in query.values()):
                    raise ValueError("one date range required")
                ledger = CallLedger(str(self.exchange.project))
                with ledger.exchange.connect() as db:
                    rows = db.execute("SELECT * FROM call_records ORDER BY recorded_at,id LIMIT 10001").fetchall()
                if len(rows) > 10000:
                    raise ValueError("calendar record limit exceeded")
                calls = []
                for row in rows:
                    item = dict(row)
                    for field in ("metadata", "result", "review"):
                        item[field] = json.loads(item[field]) if item[field] else None
                    calls.append(item)
                calendar = build_calendar(dict(schema=1, project=str(self.exchange.project), calls=calls,
                                              granularity="client_invocation", coverage="instrumented entries only"),
                                          query["start"][0], query["end"][0])
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "calendar metadata or date range unavailable"})
                return
            self._send_json(HTTPStatus.OK, calendar)
            return
        if parsed.path == "/api/workbench/context-audit":
            try:
                query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                if set(query) != {"task_id"} or len(query["task_id"]) != 1:
                    raise ValueError("one task ID required")
                audit = self.exchange.context_history(query["task_id"][0])
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "task audit unavailable; refresh task"})
                return
            self._send_json(HTTPStatus.OK, audit)
            return
        if parsed.path == "/api/workbench/project-context":
            try:
                brief = read_brief(str(self.exchange.project), include_content=True)
            except (EvidenceError, OSError, UnicodeError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "project brief unavailable or changed"})
                return
            self._send_json(HTTPStatus.OK, brief)
            return
        if parsed.path == "/api/workbench/calls":
            try:
                query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                if set(query) - {"limit", "offset"} or any(len(value) != 1 for value in query.values()):
                    raise ValueError("invalid page parameters")
                page = CallLedger(str(self.exchange.project)).page(
                    limit=int(query.get("limit", ["50"])[0]),
                    offset=int(query.get("offset", ["0"])[0]))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid page parameters"})
                return
            self._send_json(HTTPStatus.OK, page)
            return
        if parsed.path == "/api/workbench/status":
            tasks = [self.exchange.get(item["id"]) for item in self.exchange.list_tasks(limit=None)]
            counts = {}
            for item in tasks:
                st = item["state"]
                counts[st] = counts.get(st, 0) + 1
            self._send_json(HTTPStatus.OK, {
                "connected": True,
                "project": str(self.exchange.project),
                "capabilities": {
                    "conversation_wakeup": False,
                    "model_switch": "manual",
                    "acceptance": "controller_only",
                },
                "counts": counts,
                "tasks": tasks,
            })
            return
        if parsed.path == "/api/workbench/handoff":
            self._send_json(HTTPStatus.OK, self.exchange.handoff_snapshot())
            return
        if parsed.path == "/api/workbench/tree":
            from workspace_tree import WorkspaceTreeError, scan_workspace_tree
            try:
                query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=False)
                if set(query) - {"max_depth"} or any(len(v) != 1 for v in query.values()):
                    raise WorkspaceTreeError("invalid tree query")
                depth = int(query.get("max_depth", ["4"])[0])
                tree = scan_workspace_tree(str(self.exchange.project), max_depth=depth)
            except (ValueError, WorkspaceTreeError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "workspace tree unavailable or invalid depth"})
                return
            self._send_json(HTTPStatus.OK, tree)
            return
        if parsed.path == "/api/workbench/file":
            from workspace_tree import WorkspaceTreeError, read_workspace_file
            try:
                query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                if set(query) != {"path"} or len(query["path"]) != 1:
                    raise WorkspaceTreeError("one relative path required")
                file_data = read_workspace_file(str(self.exchange.project), query["path"][0])
            except (ValueError, WorkspaceTreeError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "file unavailable or not allowlisted for read-only viewing"})
                return
            self._send_json(HTTPStatus.OK, file_data)
            return
        if parsed.path.startswith("/api/workbench/v2/"):
            try:
                import api_v2_routes
            except ImportError:
                self._send_json(HTTPStatus.NOT_IMPLEMENTED, {"error": "v2 routes not mounted yet"})
                return
            api_v2_routes.handle_get(self, parsed)
            return
        allowed_static = {"/", "/index.html", "/app.js", "/styles.css", "/calendar.json",
                          "/modules/workbench_v2.css", "/modules/strength_and_board.js", "/modules/memory_and_pool.js"}
        if parsed.path not in allowed_static:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        super().do_GET()

    def do_POST(self):
        if not self._local_request():
            return
        if self.headers.get_content_type() != "application/json":
            self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "application/json required"})
            return
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/workbench/v2/"):
            try:
                import api_v2_routes
            except ImportError:
                self._send_json(HTTPStatus.NOT_IMPLEMENTED, {"error": "v2 routes not mounted yet"})
                return
            api_v2_routes.handle_post(self, parsed)
            return
        if parsed.path not in ("/api/workbench/recover", "/api/workbench/tasks"):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "unknown endpoint"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid content-length"})
            return
        if length <= 0 or length > (65536 if parsed.path.endswith("/tasks") else 16384):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid request body size"})
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid json"})
            return
        if not isinstance(body, dict):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "json object required"})
            return
        if parsed.path == "/api/workbench/tasks":
            if set(body) != {"request_id", "title", "goal", "files", "acceptance"} or not isinstance(body.get("request_id"), str):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "请提供标题、目标、文件范围、验收条件和提交标识。"})
                return
            try:
                task = self.exchange.enqueue(**body)
            except EvidenceError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "文件范围不可用：请使用当前项目内已存在的普通源码或文档。"})
                return
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "任务内容不符合要求，或提交标识已用于不同内容。请检查输入后重新创建。"})
                return
            self._send_json(HTTPStatus.CREATED, {"ok": True, "task": task})
            return
        task_id = body.get("task_id")
        action = body.get("action", "requeue")
        reason = body.get("reason", "")
        expected_claim = body.get("expected_claim")
        if not isinstance(expected_claim, str):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "expected claim required; refresh task"})
            return
        try:
            updated = self.exchange.recover(task_id, reason, action=action, expected_claim=expected_claim)
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        self._send_json(HTTPStatus.OK, {"ok": True, "task": updated})


def create_ui_server(exchange, host: str = "127.0.0.1", port: int = 18771) -> ThreadingHTTPServer:
    """Create a loopback-only HTTP server for the bound project's UI."""
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("UI server must bind to loopback only")
    ui_dir = Path(exchange.project) / "工作台新界面"
    if not ui_dir.is_dir():
        raise ValueError(f"UI directory not found: {ui_dir}")
    handler = partial(WorkbenchUIHandler, exchange=exchange, directory=str(ui_dir))
    return ThreadingHTTPServer((host, port), handler)


def serve_ui(exchange, host: str = "127.0.0.1", port: int = 18771) -> None:
    """Run the loopback UI server until interrupted."""
    server = create_ui_server(exchange, host=host, port=port)
    print(f"Workbench UI serving {exchange.project} at http://{host}:{server.server_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
