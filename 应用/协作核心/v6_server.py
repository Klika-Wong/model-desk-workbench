"""Loopback-only Starlette HTTP/SSE contract for the V6 desktop workbench."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
import json
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import threading

import httpx
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.routing import Route
from sse_starlette.sse import EventSourceResponse
import uvicorn

from env_resolver import resolve_environment
from agent_memory import client_store, pool_directories
from feedback_inbox import FeedbackInbox
from memory_flow import _validated_project, _unlinked
from model_cards import refresh_workbuddy_catalog_standalone
from pool_import import scan_pool_tree, import_to_project, export_to_pool
from stage_executors import resolve_opencode_cli
from v6_collector import NativeCollector
from v6_runner import EventBus, RunManager, TerminalManager, compress_context
from v6_store import V6Store, ZONE, digest, dumps, safe_relative
from workspace_tree import scan_workspace_tree, read_workspace_file
import worktree_runner
import workspace_hub


class WorkbenchService:
    def __init__(self, project, *, runner_override=None, hosts_override=None, pick_directory=None,
                 sessions_root=None, stats_runner=None):
        self.root = _validated_project(project)
        self.active_project = self.root
        self.lock = threading.RLock()
        self.projects = {}
        self.runner_override = runner_override
        self.hosts_override = hosts_override
        self.pick_directory = pick_directory
        self.sessions_root = sessions_root
        self.stats_runner = stats_runner
        self.context(self.root)

    def context(self, project=None):
        with self.lock:
            path = project or self.active_project
            key = str(path)
            if key not in self.projects:
                store = V6Store(path, hosts_override=self.hosts_override)
                bus = EventBus()
                self.projects[key] = dict(store=store, bus=bus,
                    runs=RunManager(store, bus, runner_override=self.runner_override),
                    terminal=TerminalManager(path, bus))
            return self.projects[key]

    @property
    def bus(self):
        """An SSE connection stays bound to the project selected at connection time."""
        return self.context()["bus"]

    def roots(self):
        return worktree_runner.load_workspace_roots(self.root)

    def active(self):
        return {"name": self.active_project.name, "path": str(self.active_project)}

    def bootstrap(self):
        ctx = self.context()
        store = ctx["store"]
        memory = store.memory_query()
        return dict(active_project=self.active(), projects=self.roots(), hosts=store.hosts(), pool=store.pool(),
                    runs=store.list_runs(), worktrees=worktree_runner.list_task_worktrees(store.project),
                    memory_counts=memory["counts"], context_status=memory["context_status"])

    def has_running(self):
        return any(any(s["state"] in ("running", "reviewing") for s in run["stages"])
                   for ctx in self.projects.values() for run in ctx["store"].list_runs())

    def shutdown(self):
        for ctx in list(self.projects.values()):
            ctx["bus"].close()
        for ctx in list(self.projects.values()):
            ctx["terminal"].shutdown()
            ctx["runs"].shutdown()

    def catalog(self, store, host):
        if host == "workbuddy":
            cfg = store.cards.get_workbuddy_config()
            result = refresh_workbuddy_catalog_standalone(cfg["home"], cfg["profile"])
            store.cards.save_workbuddy_catalog(result)
            models = store.cards.list_refreshed_workbuddy_models()
        elif host == "local":
            with httpx.Client(timeout=5, trust_env=False) as client:
                response = client.get("http://127.0.0.1:11434/api/tags")
                response.raise_for_status()
                models = [m["name"] for m in response.json().get("models", [])]
        elif host in ("opencode", "gemini"):
            command = ([resolve_opencode_cli(), "models"] if host == "opencode" else
                       [shutil.which("gemini.cmd") or shutil.which("gemini") or "gemini", "--list-models"])
            result = subprocess.run(command, cwd=store.project, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=30,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                raise ValueError(result.stderr.strip() or "模型目录刷新失败")
            models = [line.strip().split(" (")[0] for line in result.stdout.splitlines()
                      if line.strip() and not line.startswith(" ") and
                      ("/" in line if host == "opencode" else " (" in line)]
        else:
            raise ValueError("不支持此宿主目录刷新")
        models = list(dict.fromkeys(models))
        known = {(e["host"], e["model"]) for e in store.pool()["entries"]}
        for model in models:
            if (host, model) not in known:
                store.upsert_model(dict(host=host, model=model, tier="local" if host == "local" else "standard",
                                        default_effort="default" if host in ("local", "gemini") else "medium", enabled=True))
        return dict(host=host, models=models, pool=store.pool())

    def dispatch(self, method, path, query, data):
        if path == "usage/atlas/collect" and method == "POST":
            selected = next((r["path"] for r in self.roots() if r["path"] == data.get("project")), None)
            if selected is None:
                raise ValueError("请选择已登记项目")
            measured = NativeCollector(Path(selected), sessions_root=self.sessions_root, stats_runner=self.stats_runner)
            return dict(report=measured.collect())
        if path == "usage/atlas" and method == "GET":
            from usage_atlas import usage_atlas
            report = usage_atlas(self.roots(), query)
            if query.get("view") == "contributions":
                models = {r["model"] or "未标注型号" for p in report["projects"] for r in p["days"]}
                report["model_slots"] = self.context(self.root)["store"].usage_model_slots(models)
            return report
        ctx = self.context()
        store, runner, terminal = ctx["store"], ctx["runs"], ctx["terminal"]
        if path == "bootstrap" and method == "GET":
            return self.bootstrap()
        if path == "workspace" and method == "GET":
            return workspace_hub.overview(self.root, store)
        if path == "workspace/document" and method == "POST":
            return dict(document=workspace_hub.document(self.root, store, write=True))
        if path == "workspace/mount" and method == "POST":
            result = workspace_hub.mount(self.root, store.project, data.get("path"), data.get("name", ""))
            workspace_hub.document(self.root, store, write=True)
            return dict(sources=result)
        if path == "workspace/source-files" and method == "GET":
            return workspace_hub.source_files(self.root, store.project, query.get("id"))
        if path == "workspace/source-read" and method == "GET":
            return workspace_hub.source_read(self.root, store.project, query.get("id"), query.get("path"))
        if path == "workspace/legacy-memory" and method == "GET":
            return workspace_hub.legacy_memory(store.project)
        if path == "workspace/legacy-tasks" and method == "GET":
            return workspace_hub.legacy_tasks(store.project)
        if path == "usage/native" and method == "GET":
            return dict(opencode=store.get_value("opencode_native", None), report=store.get_value("native_refresh_report"))
        if path == "usage/sync-opencode" and method == "POST":
            note = NativeCollector(store, stats_runner=self.stats_runner).collect_opencode()
            return dict(opencode=store.get_value("opencode_native", None), note=note)
        if path == "projects/select" and method == "POST":
            selected = data.get("path")
            if data.get("pick_dialog"):
                if not self.pick_directory:
                    raise ValueError("当前宿主未连接原生目录选择器")
                selected = self.pick_directory()
                if not selected:
                    return dict(ok=False, cancelled=True, error="已取消选择")
            selected = _validated_project(selected)
            with self.lock:
                self.context(selected)
                roots = worktree_runner.add_workspace_root(self.root, selected)
                self.active_project = selected
            return dict(active_project=self.active(), projects=roots)
        if path == "projects/remove" and method == "POST":
            with self.lock:
                roots = worktree_runner.remove_workspace_root(self.root, data.get("path"))
                if str(self.active_project).casefold() == str(Path(data["path"]).resolve()).casefold():
                    self.active_project = self.root
            return dict(projects=roots)
        if path == "runs":
            if method == "GET":
                return dict(runs=store.list_runs())
            if method == "POST":
                return dict(run=runner.create(data))
        parts = path.split("/")
        if len(parts) >= 3 and parts[0] == "runs":
            rid = parts[1]
            if parts[2:] == ["cancel"] and method == "POST":
                return dict(run=runner.cancel(rid, data.get("reason", "用户停止")))
            if parts[2:] == ["diff"] and method == "GET":
                return runner.diff(rid, query.get("path", ""))
            if len(parts) == 5 and parts[2] == "stages" and method == "POST":
                sid, action = parts[3:]
                if action == "start":
                    return dict(run=runner.start(rid, sid, data.get("allow_failover")))
                if action == "recover":
                    return dict(run=runner.recover(rid, sid, data))
                if action == "verdict":
                    return dict(run=runner.verdict(rid, sid, data))
                if action == "auto-review":
                    return dict(run=runner.auto_review(rid, sid, data))
        if path == "files/tree" and method == "GET":
            tree = scan_workspace_tree(store.project)
            entries = []
            only_changed = query.get("only_changed", "false").lower() == "true"
            def flatten(node, depth=-1):
                if depth >= 0 and (not only_changed or node.get("status") or node.get("changed_count")):
                    entries.append({k: node.get(k, "") for k in ("path", "name", "kind", "status")} | {"depth": depth})
                for child in node.get("children", []):
                    flatten(child, depth + 1)
            flatten(tree["tree"])
            for rel in tree["deleted_files"]:
                entries.append(dict(path=rel, name=Path(rel).name, kind="file", status="D", depth=rel.count("/")))
            return dict(tracking_mode=tree["tracking_mode"], changed_count=tree["tree"]["changed_count"] + len(tree["deleted_files"]),
                        rules=tree["tree"]["rules"], env=resolve_environment(store.project), entries=entries)
        if path == "files/read" and method == "GET":
            safe_relative(store.project, query.get("path", ""))
            return dict(read_workspace_file(store.project, query.get("path", "")), truncated=False)
        if path == "pool/upsert" and method == "POST":
            return dict(pool=store.upsert_model(data))
        if path == "pool/workflow" and method == "POST":
            return dict(workflow=store.save_workflow(data))
        if path == "pool/catalog-refresh" and method == "POST":
            return self.catalog(store, data.get("host"))
        if path == "usage/calendar" and method == "GET":
            stamp = datetime.now(ZONE)
            return store.usage_calendar(int(query.get("year", stamp.year)), int(query.get("month", stamp.month)),
                                        query.get("metric", "output_tokens"), query.get("date", ""))
        if path == "usage/collect-native" and method == "POST":
            if data.get("project", str(store.project)) != str(store.project):
                raise ValueError("工作目录已切换，请重新刷新")
            report = NativeCollector(store, sessions_root=self.sessions_root, stats_runner=self.stats_runner).collect()
            return dict(report, opencode=store.get_value("opencode_native"))
        if path == "memory" and method == "GET":
            return store.memory_query(query.get("stage"), query.get("q", ""))
        if path == "memory/mutate" and method == "POST":
            return store.memory_mutate(data, authenticated=True)
        if (path, method) in {("memory/private", "GET"), ("memory/private", "POST")}:
            params = query if method == "GET" else data
            if params.get("project") != str(store.project):
                raise ValueError("工作目录已切换，请重新选择")
            client = params.get("client", "")
            private = client_store(store.project, client)
            if method == "GET":
                return dict(entries=private.query(q=params.get("q", ""), limit=100)["entries"])
            if params.get("action") == "note":
                title, body = params.get("title"), params.get("body")
                if not isinstance(title, str) or not title.strip() or not isinstance(body, str) or not body.strip():
                    raise ValueError("请填写标题与内容")
                return private.append_event("user", "propose", "fact", dict(title=title, body=body, scope="private"))
            if params.get("action") == "propose-project":
                with store.lock:
                    source_id = params.get("entry_id")
                    entry = private.get_entry(source_id)
                    if not entry:
                        raise ValueError("私有笔记不存在")
                    target = digest(f"{client}/{source_id}")
                    existing = store.memory.get_entry(target)
                    if existing:
                        return dict(entry_id=target)
                    return store.memory.append_event("user", "propose", entry["kind"],
                        dict(title=entry["title"], body=entry["body"], private_source={"client": client, "id": source_id}),
                        entry_id=target, fact_time=entry["fact_time"])
            raise ValueError("请选择私有笔记操作")
        if path == "memory/canvas" and method == "POST":
            if data.get("project", str(store.project)) != str(store.project):
                raise ValueError("工作目录已切换，请重新刷新")
            layout = data.get("layout")
            if not isinstance(layout, dict) or layout.get("version") != 1 or not isinstance(layout.get("nodes"), list) or not isinstance(layout.get("edges"), list):
                raise ValueError("画布布局格式不正确")
            store.set_value("canvas", layout)
            return {}
        if path in ("memory/share", "memory/task-context") and method == "POST":
            if data.get("project") != str(store.project):
                raise ValueError("工作目录已改变，请重新选择记忆")
            entry = next((e for e in store.memory_query("active")["entries"]
                          if e["id"] == data.get("entry_id")), None)
            if not entry:
                raise ValueError("请选择当前项目的有效记忆")
            if path == "memory/task-context":
                key = "memory_block:" + entry["id"]
                with store.lock:
                    block_id = store.get_value(key)
                    if not block_id:
                        block = store.archive.capture(entry["title"] + "\n" + entry["text"])
                        block_id = block["id"]
                        store.set_value(key, block_id)
                    return dict(block_id=block_id)
            if data.get("scope") == "public":
                directory = pool_directories(store.project)["public"]
            elif data.get("scope") == "child":
                name = data.get("child", "")
                if not name or name.startswith(".") or Path(name).name != name or ":" in name:
                    raise ValueError("请填写直接子项目目录名")
                child = _validated_project(store.project / name)
                if child.parent != store.project:
                    raise ValueError("请选择当前目录的直接子项目")
                directory = store.project / ".workbench-family" / child.name
            else:
                raise ValueError("请选择分享范围")
            return export_to_pool(entry, directory, "")
        if (path, method) in {("memory/scan-pool", "GET"), ("memory/import-pool", "POST")}:
            params = query if method == "GET" else data
            pools = pool_directories(store.project)
            scope = params.get("scope", "public")
            if params.get("pool_dir"):
                scope = next((k for k, v in pools.items() if v == Path(params["pool_dir"])), None)
            if scope not in pools or params.get("project", str(store.project)) != str(store.project):
                raise ValueError("来源不属于当前项目，请重新选择")
            directory = pools[scope]
            _unlinked(directory)
            if method == "GET":
                tree = scan_pool_tree(directory) if directory.exists() else {"children": []}
                return dict(pool_dir=str(directory), tree=tree)
            with store.lock:
                result = import_to_project(directory, data.get("paths", []), store.memory, source_scope=scope)
            return dict(imported=result["count"])
        if path == "context/capture" and method == "POST":
            result = store.archive.capture(data.get("content"), task_id=data.get("task_id"))
            if data.get("source_label"):
                store.set_value("context_source:" + result["id"], str(data["source_label"]))
            block = store.archive.expand(result["id"])
            block.update(chars=len(block["content"]), source_label=data.get("source_label", ""))
            return dict(block=block)
        if path == "context/compress" and method == "POST":
            return compress_context(store, data)
        if path == "context/expand" and method == "GET":
            return dict(expanded=store.archive.expand(query.get("block_id"), recursive=True, task_id=query.get("task_id") or None))
        if path == "terminal/exec" and method == "POST":
            return terminal.execute(data.get("session_id", "default"), data.get("command"))
        if path == "terminal/kill" and method == "POST":
            terminal.kill(data.get("session_id", "default"))
            return {}
        if path == "handoff" and method == "GET":
            lines = [f"# 项目交接：{store.project.name}"]
            for run in store.list_runs():
                lines.append(f"\n## {run['title']} · {run['run_id']} · {run['state']}")
                for stage in run["stages"]:
                    lines.append(f"- {stage['title']} [{stage['state']}] SHA256={stage['handoff_sha256']}")
                    if stage.get("error"):
                        lines.append("  " + stage["error"])
            text = "\n".join(lines)
            return dict(summary_text=text, sha256=digest(text), feedback=FeedbackInbox(store.project).list_items())
        if path == "feedback" and method == "POST":
            inbox = FeedbackInbox(store.project)
            if data.get("action") == "create":
                inbox.submit(data.get("title"), data.get("detail"), source="v6-desktop")
            elif data.get("action") == "update":
                inbox.update_state(data.get("id", ""), data.get("state"), data.get("note", ""))
            else:
                raise ValueError("不支持的反馈操作")
            return dict(items=inbox.list_items())
        raise KeyError("接口不存在")


def create_app(project, *, auth_nonce=None, runner_override=None, hosts_override=None,
               pick_directory=None, dist_dir=None, sessions_root=None, stats_runner=None):
    auth_nonce = auth_nonce or secrets.token_hex(32)
    service = WorkbenchService(project, runner_override=runner_override, hosts_override=hosts_override,
                               pick_directory=pick_directory, sessions_root=sessions_root, stats_runner=stats_runner)
    dist = Path(dist_dir) if dist_dir else Path(__file__).resolve().parents[1] / "前端v6/dist"

    @asynccontextmanager
    async def lifespan(app):
        yield
        await run_in_threadpool(service.shutdown)

    async def api(request: Request):
        try:
            data = {}
            if request.method == "POST":
                body = await request.body()
                if len(body) > 2_000_000:
                    raise ValueError("请求内容超过 2MB")
                data = json.loads(body) if body else {}
                if not isinstance(data, dict):
                    raise ValueError("请求必须为 JSON 对象")
            result = await run_in_threadpool(service.dispatch, request.method, request.path_params["path"],
                                             dict(request.query_params), data)
            return JSONResponse(dict(ok=True) | result)
        except PermissionError as exc:
            return JSONResponse(dict(ok=False, error=str(exc)), status_code=403)
        except KeyError as exc:
            return JSONResponse(dict(ok=False, error=str(exc)), status_code=404)
        except (ValueError, TypeError, OSError, RuntimeError, subprocess.SubprocessError, httpx.HTTPError) as exc:
            return JSONResponse(dict(ok=False, error=f"操作失败：{exc}"), status_code=400)
        except Exception as exc:
            return JSONResponse(dict(ok=False, error=f"服务内部错误：{type(exc).__name__}"), status_code=500)

    async def events(request):
        last_id = request.headers.get("last-event-id", "")
        if last_id and not last_id.isdecimal():
            return JSONResponse(dict(ok=False, error="事件游标格式错误"), status_code=400)
        return EventSourceResponse(service.bus.events(request), ping=15)

    async def index(request):
        target = dist / "index.html"
        _unlinked(target)
        text = target.read_text(encoding="utf-8") if target.is_file() else (
            "<!doctype html><html><head><meta charset='utf-8'><title>个人中台 V6</title></head>"
            "<body style='background:#11151c;color:#dce6f3;font-family:system-ui;padding:4rem'>"
            "<h1>个人中台 V6</h1><p>后端已就绪，等待前端构建。</p></body></html>")
        bootstrap = dumps(dict(apiBase="", nonce=auth_nonce, initialTheme="dark")).replace("<", "\\u003c")
        script = "<script>window.__WB_BOOTSTRAP__ = " + bootstrap + ";</script>"
        text = text.replace("<head>", "<head>" + script, 1) if "<head>" in text else script + text
        response = HTMLResponse(text)
        # Static module requests cannot attach custom headers. This cookie is
        # accepted for assets only; every API still requires its explicit nonce.
        response.set_cookie("wb_asset_nonce", auth_nonce, httponly=True, samesite="strict")
        return response

    async def asset(request):
        try:
            target = safe_relative(dist, request.path_params["path"])
            if not target.is_file():
                raise ValueError("资源不存在")
            return FileResponse(target)
        except (ValueError, OSError):
            return JSONResponse(dict(ok=False, error="资源不存在"), status_code=404)

    app = Starlette(routes=[Route("/", index), Route("/api/v6/events", events),
                            Route("/api/v6/{path:path}", api, methods=["GET", "POST"]),
                            Route("/{path:path}", asset)], lifespan=lifespan)
    app.state.service = service
    app.state.auth_nonce = auth_nonce

    async def authenticate(request, call_next):
        host = request.url.hostname
        origin = request.headers.get("origin")
        provided = request.headers.get("x-wb-nonce") or request.query_params.get("nonce") or ""
        is_asset = request.url.path != "/" and not request.url.path.startswith("/api/")
        if is_asset and not provided:
            provided = request.cookies.get("wb_asset_nonce", "")
        trusted_origin = f"{request.url.scheme}://{request.url.netloc}"
        if host != "127.0.0.1" or (origin and origin != trusted_origin) or not secrets.compare_digest(
                provided.encode("utf-8"), auth_nonce.encode("utf-8")):
            return JSONResponse(dict(ok=False, error="本地会话认证失败"), status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    app.add_middleware(BaseHTTPMiddleware, dispatch=authenticate)
    return app


class ServerHandle:
    """Reserve the listening socket before the UI loads; no free-port race."""
    def __init__(self, project, *, port=0, **kwargs):
        self.app = create_app(project, **kwargs)
        self.auth_nonce = self.app.state.auth_nonce
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.bind(("127.0.0.1", port))
        self.socket.listen(128)
        self.port = self.socket.getsockname()[1]
        # pythonw (the desktop shortcut) has no stdout/stderr for isatty().
        config = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning",
                                access_log=False, use_colors=False)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.socket]}, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.app.state.service.shutdown()
        self.server.should_exit = True
        if self.thread.is_alive():
            self.thread.join(5)
        self.socket.close()

    shutdown = stop


def start_server(project, **kwargs):
    return ServerHandle(project, **kwargs).start()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--port", type=int, default=18776)
    args = parser.parse_args()
    handle = start_server(args.project, port=args.port)
    print(f"http://127.0.0.1:{handle.port}/?nonce={handle.auth_nonce}")
    try:
        handle.thread.join()
    except KeyboardInterrupt:
        handle.stop()
