"""Loopback-only Starlette HTTP/SSE contract for the V6 desktop workbench."""
from __future__ import annotations

from contextlib import asynccontextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time

import v6_httpx as httpx
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.routing import Route
from sse_starlette.sse import EventSourceResponse
import uvicorn

from antigravity_acp import AntigravityChat
from env_resolver import resolve_environment
from room_meter import RoomCompanyUsage as CompanyUsage
import desktop_chat_bridge
from memory_flow import _validated_project, _unlinked
from model_cards import refresh_workbuddy_catalog_standalone
from project_cache import ProjectCache, ProjectLease
from resource_control import ResourceControl
from workbench_resources import ResourceMonitor
from stage_executors import recover_stage_context, resolve_opencode_cli
from v6_runner import EventBus, RunManager, TerminalManager, compress_context
from v6_store import V6Store, ZONE, digest, dumps, safe_relative
from workspace_tree import scan_workspace_tree, read_workspace_file, resolve_effective_rules
import worktree_runner
import workspace_hub


# Only the HTTP boundary sets this value. Starlette copies it into the worker.
# A missing header denotes the initial selection only, never the latest one.
_http_epoch = ContextVar("workbench_http_epoch", default=None)


class TaskProjectConflict(ValueError):
    """The task action came from a project that is no longer selected."""


class WorkbenchService(ProjectCache, ResourceControl):
    def __init__(self, project, *, runner_override=None, hosts_override=None, pick_directory=None,
                 sessions_root=None, stats_runner=None, native_sessions=None):
        self.root = _validated_project(project)
        self.active_project = self.root
        from knowledge_library import KnowledgeLibrary
        self.knowledge = KnowledgeLibrary(self.root)
        self.project_epoch = 0
        self.lock = threading.RLock()
        self.project_lock = threading.RLock()  # Serialize registration, removal and cold project opens.
        self._state_waits = threading.BoundedSemaphore(4)  # Leave workers available for desktop approvals.
        # Serialize machine configuration changes independently of project access.
        self.network_lock = threading.Lock()
        self._shutdown_done = False
        self.manages_desktop_services = False
        self.projects = {}
        self._init_cache()
        self.resource_monitor = ResourceMonitor()
        self.dialogue_cancellations = set()
        self.dialogue_activity = {}
        self._starting = 0
        self._desktop_exiting = False
        self.runner_override = runner_override
        self.hosts_override = hosts_override
        self.connect_claude_projects = None
        self.pick_directory = pick_directory
        self.company_usage = CompanyUsage(codex_root=sessions_root, roots=self.roots)
        self.sessions_root = sessions_root
        self.stats_runner = stats_runner
        self.native_sessions = native_sessions
        workspace_hub.import_desktop_projects(self.context(self.root)["store"])
        recover_stage_context(self.root)

    def context(self, project=None, *, lease=None):
        with self.lock:
            path = project or self.active_project
            key = str(path)
            if key in self.projects:
                return self._touch(key, lease)
        with self.project_lock:
            with self.lock:
                if key in self.projects:
                    return self._touch(key, lease)
            store = V6Store(path, hosts_override=self.hosts_override, resume=key in self._evicted)
            bus = EventBus()
            ctx = dict(store=store, bus=bus,
                runs=RunManager(store, bus, runner_override=self.runner_override, inherited_roots=self.rule_ancestors),
                terminal=TerminalManager(path, bus), agy=AntigravityChat(path, store))
            with self.lock:
                self.projects[key] = ctx
                return self._touch(key, lease)

    @property
    def bus(self):
        """An SSE connection stays bound to the project selected at connection time."""
        return self.context()["bus"]

    def roots(self):
        return worktree_runner.load_workspace_roots(self.root)

    def rule_ancestors(self, project):
        if project == self.root:
            return []
        registered = {Path(r["path"]) for r in self.roots()}
        parents = [p for p in reversed(project.parents) if p in registered and p != self.root]
        return [self.root, *parents]

    def active(self):
        project = self.active_project
        return {"name": project.name, "path": str(project)}

    def check_epoch(self, expected):
        # Caller holds self.lock or project_lock, both held on a selection change.
        if expected is not None and expected != str(self.project_epoch):
            raise TaskProjectConflict("工作目录已切换，请刷新当前项目后重试。")

    def bound_context(self, expected, *, lease=None):
        with self.lock:
            self.check_epoch(expected)
            project = self.active_project
        # Never resolve against a later selection, even on a cold open.
        return self.context(project, lease=lease)

    def activate(self, project):
        # Called under project_lock. Re-selecting the same directory is a no-op.
        with self.lock:
            if self.active_project != project:
                # Selection changes invalidate short read leases, never the user's one-turn choice.
                for key in (str(self.active_project), str(project)):
                    ctx = self.projects.get(key)
                    if ctx:
                        self._touch(key)
                    if ctx and (chat := ctx.get("agy")):
                        with chat.lock:
                            chat.read_grant = None
                self.active_project = project
                self.project_epoch += 1
            return self.project_epoch

    def bootstrap(self, *, summary=False):
        with self.lock:
            project, epoch = self.active_project, self.project_epoch
        ctx = self.context(project)
        store = ctx["store"]
        with store.lock:
            counts = store.memory.indexed_counts()
            archive_status = store.archive.status()
        roots = list(worktree_runner.workspace_directory_index(self.root).values())
        active = next((r for r in roots if Path(r["path"]) == store.project),
                      {"name": store.project.name, "path": str(store.project)})
        hosts, pool, pending = store.display_pool()
        return dict(active_project=active, project_epoch=epoch,
                    supports_worktree=(store.project / ".git").exists(),
                    projects=roots, hosts=hosts, pool=pool, pool_refresh_pending=pending,
                    runs=store.run_summaries() if summary else store.list_runs(), worktrees=worktree_runner.list_task_worktrees(store.project),
                    memory_counts=counts, context_status=archive_status)

    def has_running(self):
        with self.lock:
            if self.dialogue_cancellations or self._starting:
                return True
            projects = list(self.projects.values())
        for ctx in projects:
            chat, terminal, runs = ctx["agy"], ctx["terminal"], ctx["runs"]
            with chat.lock:
                if chat.is_busy() or chat.state["phase"] in ("connecting", "selecting") or chat.state["permissions"]:
                    return True
            with terminal.lock:
                if any(s.get("thread") and s["thread"].is_alive() for s in terminal.sessions.values()):
                    return True
            with runs._cancel_lock:
                if runs.activity:
                    return True
        return any(ctx["store"].active_run_ids() for ctx in projects)

    def prepare_exit(self, confirmed=False):
        # A new dispatch can arrive from an external client while the canvas saves.
        with self.lock:
            if not confirmed and self.has_running():
                return False
            self._desktop_exiting = True
            return True

    def activity_feed(self, *, tray=False, details=False):
        # The tray runs on the GUI thread. Skip a busy sample rather than blocking on a worker.
        if not self.lock.acquire(blocking=not tray):
            return None
        try:
            projects = list(self.projects.values())
            activity = [r for r in self.dialogue_activity.values()
                        if r["project"] in self.projects and (not tray or not r.get("ended"))]
        finally:
            self.lock.release()
        items = []
        for ctx in projects:
            chat, terminal, runs = ctx["agy"], ctx["terminal"], ctx["runs"]
            if not chat.lock.acquire(blocking=not tray):
                return None
            try:
                phase = chat.state["phase"]
                rg = chat.active_read_grant()
                if phase in ("connecting", "selecting"):
                    activity.append(dict(turn=chat.setup_id, project=chat.project, workdir=chat.workdir,
                        topic=chat.topic, host="Antigravity", model="", started=chat.setup_started,
                        status=phase, kind="setup", steps=[]))
                elif chat.activity and (not tray or not chat.activity.get("ended")):
                    activity.append(chat.progress() if not tray or details else dict(chat.activity, project=chat.project,
                        session=chat.session, workdir=chat.workdir,
                        read_granted=bool(rg),
                        read_remaining_seconds=rg["remaining_seconds"] if rg else 0,
                        read_automatic=rg["automatic"] if rg else 0,
                        waiting=len(chat.state["permissions"])))
                elif rg:
                    activity.append(chat.idle_read_activity())
                if not tray or details:
                    items.extend(dict(project=chat.project, workdir=chat.workdir, session=chat.session, **p)
                                 for p in chat.state["permissions"])
            finally:
                chat.lock.release()
            if not terminal.lock.acquire(blocking=not tray):
                return None
            try:
                activity.extend(s["activity"] for s in terminal.sessions.values()
                                if s.get("activity") and s["thread"].is_alive())
            finally:
                terminal.lock.release()
            if not runs._cancel_lock.acquire(blocking=not tray):
                return None
            try:
                activity.extend(runs.activity.values())
            finally:
                runs._cancel_lock.release()
        return dict(items=items, activity=sorted(activity, key=lambda a: a["started"], reverse=True))

    def shutdown(self):
        with self.project_lock, self.lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
            for event in self.dialogue_cancellations:
                event.set()
            projects = list(self.projects.values())
        with self.network_lock:
            if self.manages_desktop_services:
                from workbuddy_gateway import stop_desktop_gateway
                from magpie_offline import stop_compatible_service
                stop_desktop_gateway(owned_only=True)
                stop_compatible_service()
        for ctx in projects:
            ctx["bus"].close()
        for ctx in projects:
            ctx["agy"].stop()
            ctx["terminal"].shutdown()
            ctx["runs"].shutdown()

    def catalog(self, store, host, preview=False):
        if host == "workbuddy":
            cfg = store.cards.get_workbuddy_config()
            result = refresh_workbuddy_catalog_standalone(cfg["home"], cfg["profile"])
            store.cards.save_workbuddy_catalog(result)
            models = store.cards.list_refreshed_workbuddy_models()
        elif host == "local":
            from offline_model import catalog, is_offline
            # Isolated models are opt-in. A normal refresh must never enable them.
            models = catalog() if preview else []
            try:
                with httpx.Client(timeout=5, trust_env=False) as client:
                    response = client.get("http://127.0.0.1:11434/api/tags")
                    response.raise_for_status()
                    models.extend(m["name"] for m in response.json().get("models", [])
                                  if not is_offline("local", m["name"]))
            except httpx.HTTPError:
                if not models:
                    raise
        elif host in ("opencode", "gemini"):
            command = ([resolve_opencode_cli(), "models"] if host == "opencode" else
                       [shutil.which("gemini.cmd") or shutil.which("gemini") or "gemini", "--list-models"])
            from first_use import proxy_env
            from harness_keys import BoundOutput, launch_env
            base = proxy_env()
            env = launch_env(host, base) if host == "gemini" else base
            bound_output = BoundOutput(host, base, env)
            result = subprocess.run(command, cwd=store.project, env=env, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=30,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                raise ValueError("模型目录刷新失败")
            models = [line.strip().split(" (")[0] for line in result.stdout.splitlines()
                      if line.strip() and not line.startswith(" ") and
                      ("/" in line if host == "opencode" else " (" in line)]
            models = [model for model in models if bound_output.clean(model) == model]
        else:
            raise ValueError("不支持此宿主目录刷新")
        models = list(dict.fromkeys(models))
        if preview:
            return dict(host=host, models=models)
        known = {(e["host"], e["model"]) for e in store.pool()["entries"]}
        for model in models:
            if (host, model) not in known:
                store.upsert_model(dict(host=host, model=model, tier="local" if host == "local" else "standard",
                                        default_effort="default" if host in ("local", "gemini") else "medium", enabled=True))
        return dict(host=host, models=models, pool=store.pool())

    def desktop_native(self, data, receipt=None):
        """Qt only. Do not route single-use desktop consent through HTTP dispatch."""
        from native_desktop import perform
        with self._operation(), self.project_lock:
            if data.get("project") != str(self.active_project) or self._desktop_exiting:
                raise ValueError("请切回原生会话所属项目")
            return perform(self.context()["store"], data, receipt, connected=self.native_sessions)

    def dispatch(self, method, path, query, data):
        with self._operation():
            result = self._dispatch_guarded(method, path, query, data)
        if method == "POST" and path in ("projects/select", "projects/remove"):
            self.reclaim_idle(**self.cache_policy())
        return result

    def _dispatch_guarded(self, method, path, query, data):
        launching = method == "POST" and (
            path in ("workspace/task-dialogue", "terminal/exec", "agy/connect", "agy/model", "agy/prompt", "runs")
            or (path == "agy/agent" and data.get("action") != "state")
            or path.startswith("runs/"))
        if not launching:
            return self._dispatch(method, path, query, data)
        with self.lock:
            if self._shutdown_done or self._desktop_exiting:
                raise ValueError("工作台正在关闭")
            self._starting += 1
        try:
            return self._dispatch(method, path, query, data)
        finally:
            with self.lock:
                self._starting -= 1

    def _dispatch(self, method, path, query, data):
        if path == "agy/pending" and method == "GET":
            return self.activity_feed()
        if path == "agy/pending" and method == "POST":
            with self.lock:
                ctx = self.projects.get(data.get("project"))
                if not ctx:
                    raise TaskProjectConflict("授权请求所属项目已关闭。")
                chat = ctx["agy"]
                with chat.lock:
                    current = next((p for p in chat.state["permissions"] if p["id"] == data.get("id")), None)
                    if data.get("workdir") != chat.workdir:
                        raise TaskProjectConflict("执行目录已变化，请重新查看请求。")
                    if data.get("source") == "tray":
                        if self._shutdown_done or self._desktop_exiting:
                            raise ValueError("工作台正在关闭")
                    # The triggering request is gone by the time a grant is revoked.
                    # ACP checks the live session and full turn binding independently.
                    if data.get("action") == "revoke":
                        chat.action("revoke", data)
                        return {}
                    # Only the local tray calls dispatch directly. JSON cannot attest its origin.
                    if data.get("scope") == "task_read" and (
                            _http_epoch.get() is not None or data.get("source") != "tray"):
                        raise ValueError("短时只读续权须从桌面托盘明确选择。")
                    if data.get("source") == "tray":
                        if (data.get("action") or data.get("scope") not in ("once", "turn", "task_read")
                                or not current or not current.get("receipt")
                                or current["receipt"] != data.get("receipt")
                                or data.get("turn") != current.get("turn")
                                or (current.get("turn") and (chat.activity or {}).get("turn") != current["turn"])
                                or (data.get("choice") is not None and not any(
                                    o["kind"] in ("allow_once", "reject_once") and o["id"] == data["choice"]
                                    for o in current["options"]))):
                            raise ValueError("授权请求已变化，请重新查看。")
                    if not current or any(data.get(k) != current[k] for k in ("title", "detail")):
                        raise ValueError("授权请求已变化，请重新查看。")
                    chat.action("permission", data)
            return {}
        if path == "network/harness-keys" and method in ("GET", "POST"):
            import harness_keys
            with self.network_lock:
                return harness_keys.status() if method == "GET" else harness_keys.save(data)
        if os.name != "nt" and (
            path in ("network/compatible", "network/compatible/start", "network/client-models",
                     "network/antigravity/models", "workspace/resources/magpie")
            or (method == "POST" and path in ("network/client-routes", "network/antigravity"))
        ):
            raise ValueError("Magpie 桌面线路仅支持 Windows。")
        if path == "network/compatible/start" and method == "POST":
            from magpie_offline import start_compatible_service
            with self.network_lock:
                if self._shutdown_done:
                    raise ValueError("工作台正在关闭")
                self.manages_desktop_services = True
                start_compatible_service()
            return dict(ready=True)
        if path == "network/compatible" and method in ("GET","POST"):
            from compatible_endpoint import state, save
            with self.network_lock:
                return state() if method=="GET" else save(data.get("kind"),data.get("port"),data.get("key"))
        if path == "network/client-routes" and method in ("GET", "POST"):
            from desktop_routes import client_routes, apply_client
            if method == "GET":
                return client_routes()
            if "model" not in data:
                raise ValueError("请选择型号或原生线路")
            with self.network_lock:
                return apply_client(data.get("client"), data["model"])
        if path == "network/client-models" and method == "GET":
            from desktop_routes import route_models
            return dict(models=route_models(query.get("client")))
        if path == "machine/proxy-check" and method == "POST":
            from network_monitor import check_upstream
            return check_upstream()
        if path == "machine/resources" and method == "GET":
            from machine_status import resources
            return dict(resources(), workbench=self.resource_snapshot())
        if path == "machine/policy" and method == "GET":
            return self.resource_monitor.policy()
        if path == "machine/reclaim" and method == "POST":
            return self.release_idle(data)
        if path == "machine/harness" and method in ("GET", "POST"):
            from machine_status import harness_state
            if method == "POST" and type(data.get("enabled")) is not bool:
                raise ValueError("请指定自动启动开关")
            return harness_state(data["enabled"] if method == "POST" else None)
        if path == "network/antigravity/models" and method == "GET":
            from desktop_routes import route_models
            return dict(models=route_models())
        if path == "network/antigravity" and method in ("GET", "POST"):
            from desktop_routes import route_state, switch_route
            with self.network_lock:
                if method == "POST" and "model" not in data:
                    raise ValueError("缺少线路选项")
                return route_state() if method == "GET" else switch_route(data["model"])
        if path == "network/settings" and method in ("GET", "POST"):
            from first_use import network_state, save_network
            service_notice = ""
            if method == "POST":
                with self.network_lock:
                    if os.name != "nt" and data.get("gateway") is True:
                        raise ValueError("WorkBuddy 模型网关仅支持 Windows。")
                    save_network(data.get("mode"), data.get("port"), data.get("gateway"))
                    if data["gateway"]:
                        from workbuddy_gateway import start_desktop_gateway, wait_for_gateway_binding
                        if self._shutdown_done:
                            raise ValueError("工作台正在关闭")
                        self.manages_desktop_services = True
                        service_notice = wait_for_gateway_binding(start_desktop_gateway())
                    elif os.name == "nt":
                        from workbuddy_gateway import stop_desktop_gateway
                        service_notice = stop_desktop_gateway()
                    settings, warning = network_state()
            else:
                settings, warning = network_state()
                if settings.get("gateway"):
                    from workbuddy_gateway import desktop_gateway_notice
                    service_notice = desktop_gateway_notice()
            return dict(settings=settings, warning=warning or service_notice, gateway_url="http://127.0.0.1:18779")
        if path == "usage/companies/today" and method == "GET":
            return self.company_usage.today()
        if path == "usage/atlas/collect" and method == "POST":
            from v6_collector import NativeCollector
            selected = next((r["path"] for r in self.roots() if r["path"] == data.get("project")), None)
            if selected is None:
                raise ValueError("请选择已登记项目")
            measured = NativeCollector(Path(selected), sessions_root=self.sessions_root, stats_runner=self.stats_runner)
            return dict(report=measured.collect())
        if path == "usage/atlas" and method == "GET":
            from usage_atlas import usage_atlas
            if query.get("source") == "live":
                from native_atlas import native_atlas
                report = native_atlas(self.company_usage, query)
            else:
                report = usage_atlas(self.roots(), query)
            if query.get("view") == "contributions":
                models = {r["model"] or "未标注型号" for p in report["projects"] for r in p["days"]}
                report["model_slots"] = self.context(self.root)["store"].usage_model_slots(models)
            return report
        if path == "agy/agent" and method == "POST":
            requested = data.get("project")
            if not isinstance(requested, str):
                raise ValueError("缺少连接器绑定目录。")
            with self.project_lock:
                project = next((Path(r["path"]) for r in self.roots() if Path(r["path"]) == Path(requested)), None)
                if project is None:
                    raise TaskProjectConflict("此项目未登记到当前个人中台。")
                chat = self.context(project)["agy"]
            action = data.get("action")
            wait = data.get("wait_seconds", 0)
            if type(wait) is not int or not 0 <= wait <= 6 or (wait and action != "state"):
                raise ValueError("仅 state 可等待 0 至 6 秒。")
            requested_dir = data.get("workdir") or str(project)
            view = data.get("view", "full")
            turn_id, tool_id = data.get("turn_id", ""), data.get("tool_id", "")
            if (view not in ("full", "turn", "tool") or not isinstance(tool_id, str)
                    or not isinstance(turn_id, str) or (view != "full" and action not in ("state", "prompt"))
                    or (view == "tool" and (action != "state" or not turn_id or not tool_id or wait))
                    or (tool_id and view != "tool") or (turn_id and (action != "state" or view == "full"))):
                raise ValueError("对话视图或工具查询参数无效。")

            def read_state():
                # Called under the chat lock, including after a bounded wait.
                if view == "full":
                    return chat.snapshot()
                if (not data.get("session") or data["session"] != chat.session
                        or data.get("topic", "project") != chat.topic
                        or turn_id and turn_id != (chat.activity or {}).get("turn")):
                    raise TaskProjectConflict("会话、主题或轮次已变化，请核对后读取。")
                return chat.snapshot(view=view, tool_id=tool_id)

            if wait:
                # Avoid fetching or deep-copying the full transcript on every status check.
                # Never sleep under the project/session lock or wait across a turn change.
                deadline = time.monotonic() + wait
                acquired = self._state_waits.acquire(blocking=False)
                try:
                    initial = None
                    while True:
                        with chat.lock:
                            if chat.topic != data.get("topic", "project") or (data.get("session") and data["session"] != chat.session):
                                raise TaskProjectConflict("会话已切换，请核对主题与会话。")
                            if chat.session and Path(requested_dir) != Path(chat.workdir):
                                raise TaskProjectConflict("当前会话属于另一个执行目录。")
                            identity = (chat.session, (chat.activity or {}).get("turn"))
                            if initial is not None and initial != identity:
                                raise TaskProjectConflict("等待期间任务已切换，请重新核对会话。")
                            initial = identity
                            remaining = deadline - time.monotonic()
                            if (not acquired or remaining <= 0 or chat.state["phase"] != "running"
                                    or chat.state["permissions"] or chat.state.get("error")):
                                return read_state()
                        time.sleep(min(.05, remaining))
                finally:
                    if acquired:
                        self._state_waits.release()
            with chat.lock:
                if action != "connect" and chat.session and Path(requested_dir) != Path(chat.workdir):
                    raise TaskProjectConflict("当前会话属于另一个执行目录。")
                if action == "state":
                    return read_state()
                if action not in ("connect", "model", "prompt"):
                    raise ValueError("此操作须在桌面完成。")
                if action != "connect" and data.get("topic", "project") != chat.topic:
                    raise TaskProjectConflict("会话主题已切换，请重新连接原任务。")
                return chat.action(action, data)
        if path == "bootstrap" and method == "GET":
            return self.bootstrap(summary=query.get("view") == "summary")
        ctx = self.bound_context(_http_epoch.get())
        if path in ("habitat/preferences", "habitat/snapshot"):
            from cabin_service import handle
            return handle(self, method, path, data)
        store, runner, terminal = ctx["store"], ctx["runs"], ctx["terminal"]
        if path == "workspace/mcp" and method in ("GET", "POST"):
            from mcp_center import manage
            return manage(store.project, data if method == "POST" else None)
        if path == "workspace/catalog/question-models" and method == "GET":
            from evidence_question import available
            return dict(models=available(store))
        if path == "workspace/catalog/question" and method == "POST":
            from evidence_question import ask
            return ask(self.root, store, data)
        if path == "workspace/catalog" and method == "GET":
            from workspace_catalog import files
            return files(self.root, store, self.knowledge, query)
        if (path, method) in {("workspace/catalog/window","GET"), ("workspace/catalog/reference","POST")}:
            from reference_windows import preview
            return preview(self.root, store.project, query if method=="GET" else data, share=method=="POST")
        if path == "workspace/catalog/reveal" and method == "POST":
            from workspace_catalog import reveal
            return reveal(self.root, store, self.knowledge, data)
        if path.startswith("knowledge/"):
            args = dict(query if method == "GET" else data)
            args["_project"] = str(store.project)
            return self.knowledge.dispatch(method, path.split("/", 1)[1], args)
        if path == "history/continuation" and method == "POST":
            from native_relay import manage
            with self.project_lock:
                if data.get("project") != str(store.project) or self.active_project != store.project:
                    raise TaskProjectConflict("请切回接续所属项目")
                return manage(store, data)
        if path == "history/native-session" and method == "POST":
            from native_sessions import handle
            with self.project_lock:
                if data.get("project") != str(store.project) or self.active_project != store.project:
                    raise TaskProjectConflict("请切回原生会话所属项目")
                return handle(store, self.native_sessions, data)
        if path.startswith("history/"):
            from history_retention import manage, status, task_cache
            with self.lock:
                args = query if method == "GET" else data
                if args.get("project", str(store.project) if method=="GET" else None) != str(store.project) or self.active_project != store.project:
                    raise TaskProjectConflict("请切回历史记录所属项目")
                if path == "history/retention" and method == "GET":
                    return status(store)
                if path == "history/tasks" and method == "GET":
                    return task_cache(store)
                actions = {"history/retention": "settings", "history/preview": "preview", "history/cleanup": "cleanup"}
                if path in actions and method == "POST":
                    return manage(store, actions[path], data)
            raise KeyError("未知的历史记录操作")
        if path == "gemini/open" and method == "POST":
            with self.lock:
                if data.get("project") != str(self.active_project):
                    raise TaskProjectConflict("请回到要启动 Gemini CLI 的项目。")
                from gemini_launcher import launch
                return launch(self.active_project)
        if path == "workspace/dialogue-benchmark" and method == "GET":
            if query.get("project") != str(store.project):
                raise TaskProjectConflict("请切回实测所属项目")
            return dict(rows=store.get_value("dialogue-benchmark", []), notes=store.get_value("dialogue-benchmark-notes", []))
        if path == "workspace/task-progress" and method in ("GET","POST"):
            from task_dialogue import CHAT_HOSTS, shared_progress
            args = query if method == "GET" else data
            with self.lock:
                if args.get("project") != str(store.project) or self.active_project != store.project:
                    raise TaskProjectConflict("项目已切换，请回到原项目")
                host, task = args.get("host"), args.get("task_id")
                if host not in CHAT_HOSTS:
                    raise ValueError("不支持的对话宿主")
                exchange = store.ledger.exchange
                if method == "POST":
                    if type(data.get("revision")) is not int or not isinstance(data.get("summary"), str):
                        raise ValueError("请提供交接内容和刚刚读取的版本")
                    return exchange.task_handoff(task, data["summary"], data["revision"], "user")
                spec = exchange.get(task)
                result = dict(progress=shared_progress(store,spec,host), handoff=exchange.task_handoff(task))
                if args.get("context") == "1":
                    from context_policy import context_stats
                    result["context_stats"] = context_stats(store,task,host)
                return result
        if path == "workspace/task-dialogue" and method in ("GET","POST"):
            from task_dialogue import native_chat, dialogue_history
            args = query if method=="GET" else data
            if args.get("project")!=str(store.project):
                raise TaskProjectConflict("项目已切换，请回到原项目")
            task=args.get("task_id")
            spec = store.ledger.exchange.get(task)
            if method=="GET":
                host=args.get("host","codex")
                if host not in ("codex","antigravity","opencode","workbuddy","claude","gemini"): raise ValueError("不支持的对话宿主")
                return dialogue_history(store, task, host, query)
            cancel=threading.Event()
            preparing = secrets.token_hex(16)
            with self.lock:
                self.dialogue_cancellations.add(cancel)
                if data.get("action") != "reconcile" and args.get("host","codex") in ("codex","opencode","workbuddy","claude","gemini"):
                    self.dialogue_activity[preparing] = dict(turn=preparing, project=str(store.project), topic=task,
                        host=args.get("host","codex"), model=str(args.get("model") or "")[:120],
                        task_title=str(spec.get("body",{}).get("title") or "")[:120], status="preparing",
                        started=time.time(), kind="setup", steps=[])
            try:
                def report(row):
                    with self.lock:
                        self.dialogue_activity.pop(preparing, None)
                        self.dialogue_activity[row["turn"]] = row
                        finished = [key for key,r in self.dialogue_activity.items() if r.get("ended")]
                        for key in finished[:-12]:
                            del self.dialogue_activity[key]
                return native_chat(store,data,cancel,report=report)
            finally:
                with self.lock:
                    self.dialogue_activity.pop(preparing, None)
                    self.dialogue_cancellations.discard(cancel)
        if path.startswith("agy/"):
            expected = (query if method == "GET" else data).get("project")
            if expected != str(store.project):
                raise TaskProjectConflict("项目已切换，请回到原项目查看会话。")
            if path == "agy/workdirs" and method == "GET":
                from windows_project_scope import required, policy_file
                from scoped_google_relay import local_proxy_available
                from first_use import proxy_env
                dirs = worktree_runner.project_workdirs(store.project)
                scoped = [str(p) for p in dirs if policy_file(store.project, p).is_file()]
                return dict(workdirs=[str(p) for p in dirs if str(p) in scoped or not required(store.project, p)],
                            scoped_workdirs=scoped, local_relay_available=bool(scoped) and local_proxy_available(proxy_env()))
            if path == "agy/state" and method == "GET":
                if query.get("view") == "window":
                    return ctx["agy"].snapshot(view="window", cursor=query)
                return ctx["agy"].snapshot()
            if method == "POST":
                if path == "agy/permission" and data.get("scope") == "task_read":
                    raise ValueError("短时只读续权须从桌面托盘明确选择。")
                return ctx["agy"].action(path[4:], data)
            raise KeyError("未知的 Antigravity 操作")
        if method == "POST" and path == "workspace/resources/magpie":
            from magpie_tools import set_skill
            with self.lock:
                if data.get("project") != str(self.active_project) or store.project != self.active_project:
                    raise TaskProjectConflict("项目已切换，请重新打开技能分配。")
                skill, agents = data.get("skill"), data.get("agents")
                if not isinstance(skill, str) or not isinstance(agents, list) or not all(isinstance(a, str) for a in agents):
                    raise ValueError("请填写技能和客户端 ID 列表。")
                return set_skill(store.project, skill, agents)
        if path == "workspace/resources/references" and method in ("GET","POST"):
            from reference_search import search, rate
            args = query if method == "GET" else data
            if args.get("project") != str(store.project):
                raise TaskProjectConflict("项目已切换，请重新打开技能目录。")
            exchange = store.ledger.exchange
            term = args.get("query","")
            if method == "POST":
                with self.lock:
                    if self.active_project != store.project:
                        raise TaskProjectConflict("项目已切换，请重新打开技能目录。")
                    return rate(exchange,term,data.get("item_id"),data.get("rating"),memory=store.memory)
            return search(exchange,term,offset=int(query.get("offset",0)),item_id=query.get("item_id",""),
                          memory=store.memory)
        if method == "POST" and path == "workspace/resources/skills":
            from skill_sharing import manage
            with self.lock:
                if data.get("project") != str(self.active_project) or store.project != self.active_project:
                    raise TaskProjectConflict("项目已切换，请重新打开技能目录。")
                return dict(shared=manage(store.project, data.get("source"), data.get("target"), data.get("action")))
        if method == "GET" and path.startswith("workspace/resources/"):
            if query.get("project") != str(store.project):
                raise TaskProjectConflict("项目已切换，请重新打开资源目录。")
            from project_resources import invocation_page, skill_catalog
            if path == "workspace/resources/skills":
                from skill_sharing import state
                from project_resources import learned_examples, reference_examples
                shared = state(store.project)
                copies = {item["destination"] for item in shared.values()}
                from project_resources import compact_skills, discovery
                compact = query.get("view") == "index"
                choices = (discovery(store.project, refresh=query.get("refresh") == "1") if compact
                           else skill_catalog(store.project))
                skills = [skill for skill in choices
                          if str(Path(skill["path"]).parent) not in copies]
                for skill in skills:
                    if skill["scope"] == "工作台" and skill["name"] == "workbench-reference":
                        skill["examples"] = reference_examples(limit=6, include_tags=True)
                        skill["examples"].extend(learned_examples(store.project, include_tags=True))
                if compact:
                    return dict(**compact_skills(skills), shared=shared)
                return dict(skills=skills, shared=shared)
            if path == "workspace/resources/calls":
                return invocation_page(store.ledger, offset=int(query.get("offset", 0)))
            if path == "workspace/resources/magpie":
                from magpie_tools import skill_state
                return skill_state(store.project)
            raise KeyError("资源类型不存在")
        if method == "GET" and (path == "workspace/cooperative-tasks" or path.startswith("workspace/cooperative-tasks/")):
            if query.get("project") != str(store.project):
                raise TaskProjectConflict("工作目录已切换，请重新选择任务。")
            if path == "workspace/cooperative-tasks":
                return dict(tasks=store.ledger.exchange.list_tasks())
            parts = path.split("/")
            if len(parts) == 4 and parts[3] == "benefit" and len(parts[2]) == 32 and all(c in "0123456789abcdef" for c in parts[2]):
                from benefits.estimate import estimate
                return estimate(store, parts[2], connector=True)
            raise KeyError("未知的协作任务")
        if path == "workspace" and method == "GET":
            return workspace_hub.overview(self.root, store)
        if path == "workspace/guide" and method == "GET":
            guide = Path(__file__).resolve().parents[1] / "文档/工作台功能与目录.md"
            content = guide.read_text(encoding="utf-8")
            if query.get("project"):
                if query["project"] != str(store.project):
                    raise TaskProjectConflict("项目已切换，请重新打开目录说明。")
                navigation = safe_relative(store.project, ".workbench/项目导航.md")
                if navigation.is_file():
                    with navigation.open("rb") as stream:
                        raw = stream.read(32769)
                    project_map = raw.decode("utf-8-sig") if len(raw) <= 32768 else "项目导航超过 32 KiB，可在项目目录打开完整文件。"
                    content = project_map + "\n\n" + content
            return dict(content=content)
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
        if path in ("workspace/legacy-memory", "workspace/legacy-tasks") and query.get("project") not in (None, str(store.project)):
            raise TaskProjectConflict("工作目录已切换，请重新打开归档。")
        if path == "workspace/legacy-memory" and method == "GET":
            return workspace_hub.legacy_memory(store.project)
        if path == "workspace/legacy-tasks" and method == "GET":
            return workspace_hub.legacy_tasks(store.project)
        if path == "usage/account-limits" and method == "GET":
            if query.get("project") != str(store.project):
                raise TaskProjectConflict("额度来源所属项目已切换。")
            from account_limits import account_limits
            return account_limits(store, self.company_usage.codex)
        if path == "usage/antigravity-quota" and method == "GET":
            from antigravity_quota import read_quota
            return read_quota()
        if path == "usage/native" and method == "GET":
            return dict(opencode=store.get_value("opencode_native", None), report=store.get_value("native_refresh_report"))
        if path == "usage/sync-opencode" and method == "POST":
            from v6_collector import NativeCollector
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
            with self.project_lock:
                self.check_epoch(_http_epoch.get())
                target = self.projects.get(str(selected))
                if target is None:
                    target = self.context(selected)
                else:
                    target["runs"].reopen()
                target_store = target["store"]
                from project_setup import setup
                registration = setup(self.root, target_store)
                roots = worktree_runner.add_workspace_root(self.root, selected)
                recover_stage_context(selected)
                epoch = self.activate(selected)
            if self.connect_claude_projects:
                self.connect_claude_projects([selected])
            active = next(r for r in roots if Path(r["path"]) == selected)
            return dict(active_project=active, project_epoch=epoch, projects=roots, clients=registration)
        if path in ("projects/remove", "projects/open") and method == "POST":
            with self.project_lock:
                self.check_epoch(_http_epoch.get())
                target = Path(data.get("path") or "")
                index = worktree_runner.workspace_directory_index(self.root)
                if target not in index:
                    raise ValueError("此目录未登记")
                if path == "projects/open":
                    if not index[target]["available"]:
                        raise ValueError("目录不存在或已不可用")
                    os.startfile(str(_validated_project(target)), "explore")
                    return dict(path=str(target))
                roots = worktree_runner.remove_workspace_root(self.root, target)
                if self.active_project == target:
                    fallback = next((p for p in target.parents if p in index and index[p]["available"]), self.root)
                    self.activate(fallback)
                return dict(projects=roots, active_project=self.active(), project_epoch=self.project_epoch)
        if method == "POST" and (path == "runs" or path.startswith("runs/")):
            if data.get("expected_project", str(store.project)) != str(store.project):
                raise TaskProjectConflict("工作目录已切换，请回到该任务所属项目再操作。")
        if path == "runs":
            if method == "GET":
                return dict(runs=store.run_summaries() if query.get("view") == "summary" else store.list_runs())
            if method == "POST":
                return dict(run=runner.create(data))
        parts = path.split("/")
        if len(parts) >= 3 and parts[0] == "runs":
            rid = parts[1]
            if parts[2:] == ["detail"] and method == "GET":
                if query.get("project") != str(store.project):
                    raise TaskProjectConflict("工作目录已切换，请重新选择任务。")
                return dict(run=store.get_run(rid))
            if parts[2:] == ["benefit"] and method == "GET":
                if query.get("project") != str(store.project):
                    raise TaskProjectConflict("工作目录已切换，请重新选择任务。")
                from benefits.estimate import estimate
                return estimate(store, rid)
            if parts[2:] == ["cancel"] and method == "POST":
                return dict(run=runner.cancel(rid, data.get("reason", "用户停止")))
            if parts[2:] == ["diff"] and method == "GET":
                evidence = runner.diff(rid, query.get("path", ""))
                return dict(evidence, snapshot=digest(evidence["files"]))
            if parts[2:] == ["cleanup"] and method == "POST":
                return dict(run=runner.cleanup(rid))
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
            ancestors = self.rule_ancestors(store.project)
            boundary = next((p for p in [*ancestors, store.project] if store.project.is_relative_to(p)), store.project)
            rules = resolve_effective_rules(store.project, inherited_roots=ancestors)
            return dict(tracking_mode=tree["tracking_mode"], changed_count=tree["tree"]["changed_count"] + len(tree["deleted_files"]),
                        rules=rules, env=resolve_environment(boundary, store.project.relative_to(boundary)), entries=entries)
        if path == "files/read" and method == "GET":
            safe_relative(store.project, query.get("path", ""))
            return dict(read_workspace_file(store.project, query.get("path", "")), truncated=False)
        if method == "POST" and path in ("pool/upsert", "pool/workflow", "pool/catalog-refresh"):
            fields = dict(data)
            if fields.pop("project", str(store.project)) != str(store.project):
                raise TaskProjectConflict("项目已切换，请重新选择项目模型")
            if path == "pool/upsert":
                return dict(pool=store.upsert_model(fields))
            if path == "pool/workflow":
                if "v6_only_isolated" in fields and data.get("project") != str(store.project):
                    raise TaskProjectConflict("请确认要修改隔离门禁的项目")
                return dict(workflow=store.save_workflow(fields))
            return self.catalog(store, fields.get("host"), preview=fields.get("preview") is True)
        if path == "usage/calendar" and method == "GET":
            stamp = datetime.now(ZONE)
            return store.usage_calendar(int(query.get("year", stamp.year)), int(query.get("month", stamp.month)),
                                        query.get("metric", "output_tokens"), query.get("date", ""))
        if path == "usage/collect-native" and method == "POST":
            from v6_collector import NativeCollector
            if data.get("project", str(store.project)) != str(store.project):
                raise ValueError("工作目录已切换，请重新刷新")
            report = NativeCollector(store, sessions_root=self.sessions_root, stats_runner=self.stats_runner).collect()
            return dict(report, opencode=store.get_value("opencode_native"))
        if path == "memory" and method == "GET":
            if query.get("view"):
                return store.memory_view(query)
            return store.memory_query(query.get("stage"), query.get("q", ""))
        if (path, method) in {("memory/setup", "POST"), ("memory/agent-sources", "GET"),
                              ("memory/import-agents", "POST")}:
            params = query if method == "GET" else data
            if params.get("project") != str(store.project):
                raise ValueError("项目已切换，请重新打开项目记忆")
            from shared_memory import discover, import_selected
            if path == "memory/agent-sources":
                return dict(sources=discover(store.project))
            if path == "memory/import-agents":
                return import_selected(store, data.get("paths"))
            from project_setup import setup
            from claude_connection import register_projects
            with self.project_lock:
                if store.project != self.active_project:
                    raise TaskProjectConflict("项目已切换，请重新打开项目记忆")
                clients = setup(self.root, store)
                clients["claude-code"] = register_projects(self.root, [store.project])[str(store.project)]
            from project_connector import Exchange
            from project_memory_priority import priority_status
            priority = priority_status(store.project)
            return dict(clients=clients, reads=Exchange(store.project).memory_reads(), project=str(store.project),
                        priority=priority["enabled"], priority_status=priority)
        if path == "memory/priority" and method == "POST":
            from project_memory_priority import change, priority_status
            with self.project_lock:
                if self.active_project != store.project or data.get("project") != str(store.project) or type(data.get("enabled")) is not bool:
                    raise ValueError("请核对当前项目和记忆优先设置")
                change(store.project,data["enabled"])
                priority = priority_status(store.project)
                return dict(enabled=priority["enabled"], priority_status=priority)
        if path == "memory/merge-public" and method in ("GET","POST"):
            from merge_pool import merge
            values = data if method == "POST" else query
            if values.get("project") != str(store.project):
                raise TaskProjectConflict("项目已切换，请刷新合并预览")
            if method == "POST" and not isinstance(values.get("ids"),list):
                raise ValueError("请选择预览中的记忆")
            return merge(store,values["ids"] if method=="POST" else None)
        if path == "memory/mutate" and method == "POST":
            with self.lock:
                if data.get("project") != str(store.project) or self.active_project != store.project:
                    raise TaskProjectConflict("请切回记忆所属项目，再重新操作。")
                return store.memory_mutate(data, authenticated=True)
        if (path, method) in {("memory/private", "GET"), ("memory/private", "POST")}:
            params = query if method == "GET" else data
            if params.get("project") != str(store.project):
                raise ValueError("工作目录已切换，请重新选择")
            client = params.get("client", "")
            agent_id = params.get("agent_id")
            if agent_id == "":
                agent_id = None
            from agent_memory import client_store
            private = client_store(store.project, client, agent_id)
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
                    origin = {"client":client, "id":source_id}
                    if agent_id:
                        origin["agent_id"] = agent_id
                    target = digest(f"@agent/{client}/{agent_id}/{source_id}" if agent_id else f"{client}/{source_id}")
                    existing = store.memory.get_entry(target)
                    if existing:
                        return dict(entry_id=target)
                    return store.memory.append_event("user", "propose", entry["kind"],
                        dict(title=entry["title"], body=entry["body"], private_source=origin),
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
                from agent_memory import pool_directories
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
            from pool_import import export_to_pool
            return export_to_pool(entry, directory, "")
        if (path, method) in {("memory/scan-pool", "GET"), ("memory/import-pool", "POST")}:
            from agent_memory import pool_directories
            from pool_import import scan_pool_tree, import_to_project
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
            return terminal.execute(data.get("session_id", "default"), data.get("command"), data.get("execution_policy"),
                                    shell=data.get("shell", "powershell"), input_file=data.get("input_file", ""))
        if path == "terminal/kill" and method == "POST":
            terminal.kill(data.get("session_id", "default"))
            return {}
        if path == "handoff" and method == "GET":
            from feedback_inbox import FeedbackInbox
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
            from feedback_inbox import FeedbackInbox
            inbox = FeedbackInbox(store.project)
            if data.get("action") == "create":
                inbox.submit(data.get("title"), data.get("detail"), source="v6-desktop")
            elif data.get("action") == "update":
                inbox.update_state(data.get("id", ""), data.get("state"), data.get("note", ""))
            else:
                raise ValueError("不支持的反馈操作")
            return dict(items=inbox.list_items())
        raise KeyError("接口不存在")


def _room_artwork(path: str) -> bool:
    # Only packaged art. No user files, API results, HTML, code or failed responses.
    return bool(re.fullmatch(
        r"cabin/(?:(?:cast|rest|standard|compact|palette|decor|views)/[a-z0-9-]+\.webp|"
        r"partners-12\.webp|(?:sky|city|dawn|forest)\.svg)", path))


def create_app(project, *, auth_nonce=None, runner_override=None, hosts_override=None,
               pick_directory=None, dist_dir=None, sessions_root=None, stats_runner=None, native_sessions=None):
    auth_nonce = auth_nonce or secrets.token_hex(32)
    service = WorkbenchService(project, runner_override=runner_override, hosts_override=hosts_override,
                               pick_directory=pick_directory, sessions_root=sessions_root, stats_runner=stats_runner,
                               native_sessions=native_sessions)
    dist = Path(dist_dir) if dist_dir else Path(__file__).resolve().parents[1] / "前端v6/dist"

    @asynccontextmanager
    async def lifespan(app):
        from history_retention import scheduled_projects
        stop = threading.Event()
        worker = threading.Thread(target=scheduled_projects, args=(service, stop), daemon=True, name="history-retention")
        worker.start()
        knowledge_worker = threading.Thread(target=service.knowledge.scheduled, args=(stop,), daemon=True, name="knowledge-sync")
        knowledge_worker.start()
        maintenance = threading.Thread(target=service.maintain_resources, args=(stop,),
                                       daemon=True, name="project-cache")
        maintenance.start()
        try:
            with getattr(app.state, "desktop_chat", nullcontext()):
                yield
        finally:
            stop.set()
            await run_in_threadpool(maintenance.join)
            await run_in_threadpool(worker.join)
            await run_in_threadpool(knowledge_worker.join)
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
            binding = _http_epoch.set(request.headers.get("x-wb-project-epoch", "0"))
            try:
                result = await run_in_threadpool(service.dispatch, request.method, request.path_params["path"],
                                                 dict(request.query_params), data)
            finally:
                _http_epoch.reset(binding)
            return JSONResponse(dict(ok=True) | result)
        except TaskProjectConflict as exc:
            return JSONResponse(dict(ok=False, error=str(exc)), status_code=409)
        except PermissionError as exc:
            return JSONResponse(dict(ok=False, error=str(exc)), status_code=403)
        except KeyError as exc:
            return JSONResponse(dict(ok=False, error=str(exc)), status_code=404)
        except (ValueError, TypeError, OSError, RuntimeError, subprocess.SubprocessError, httpx.HTTPError) as exc:
            from network_monitor import issue
            group = request.path_params["path"].partition("/")[0]
            if group in {"network","machine","agy","pool","usage","memory","runs","workbuddy"}:
                issue(group,type(exc).__name__,exc.response.status_code if isinstance(exc,httpx.HTTPStatusError) else None)
            return JSONResponse(dict(ok=False, error=f"操作失败：{exc}"), status_code=400)
        except Exception as exc:
            return JSONResponse(dict(ok=False, error=f"服务内部错误：{type(exc).__name__}"), status_code=500)

    class ProjectEvents(EventSourceResponse):
        async def __call__(self, scope, receive, send):
            try:
                await super().__call__(scope, receive, send)
            finally:
                service._release(self.lease)

    async def events(request):
        last_id = request.headers.get("last-event-id", "")
        if last_id and not last_id.isdecimal():
            return JSONResponse(dict(ok=False, error="事件游标格式错误"), status_code=400)
        lease = ProjectLease()
        try:
            ctx = await run_in_threadpool(service.bound_context, request.query_params.get("project_epoch", "0"), lease=lease)
        except TaskProjectConflict as exc:
            service._release(lease)
            return JSONResponse(dict(ok=False, error=str(exc)), status_code=409)
        except BaseException:
            service._release(lease)
            raise

        def snapshot():
            store = ctx["store"]
            runs = store.run_summaries() if request.query_params.get("view") == "summary" else store.list_runs()
            return dict(runs=runs, terminal=ctx["terminal"].status("default"))

        try:
            response = ProjectEvents(ctx["bus"].events(request, snapshot), ping=15)
            response.lease = lease
            return response
        except BaseException:
            service._release(lease)
            raise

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
    app.state.chat_key = secrets.token_hex(32)

    async def authenticate(request, call_next):
        host = request.url.hostname
        origin = request.headers.get("origin")
        provided = request.headers.get("x-wb-nonce") or request.query_params.get("nonce") or ""
        is_asset = request.url.path != "/" and not request.url.path.startswith("/api/")
        if is_asset and not provided:
            provided = request.cookies.get("wb_asset_nonce", "")
        trusted_origin = f"{request.url.scheme}://{request.url.netloc}"
        expected_key = auth_nonce
        if request.url.path == desktop_chat_bridge.CHAT_PATH and request.method == "HEAD":
            challenge = request.headers.get("x-wb-challenge", "")
            peer = request.client
            if (host != "127.0.0.1" or origin is not None or not peer or peer.host != "127.0.0.1"
                    or "x-forwarded-for" in request.headers or len(challenge) != 32
                    or any(c not in "0123456789abcdef" for c in challenge)):
                return Response(status_code=403)
            proof = desktop_chat_bridge.instance_proof(app.state.chat_key, challenge, peer.port)
            return Response(status_code=204, headers={"X-WB-Proof": proof, "Cache-Control": "no-store"})
        if request.url.path == desktop_chat_bridge.CHAT_PATH and request.method == "POST" and not origin:
            provided = request.headers.get("x-wb-chat") or ""
            expected_key = app.state.chat_key
        if host != "127.0.0.1" or (origin and origin != trusted_origin) or not secrets.compare_digest(
                provided.encode("utf-8"), expected_key.encode("utf-8")):
            return JSONResponse(dict(ok=False, error="本地会话认证失败"), status_code=403)
        response = await call_next(request)
        art = (is_asset and request.method == "GET" and response.status_code == 200
               and _room_artwork(request.url.path[1:]))
        response.headers["Cache-Control"] = "private, max-age=300" if art else "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    app.add_middleware(BaseHTTPMiddleware, dispatch=authenticate)
    return app


class ServerHandle:
    """Reserve the listening socket before the UI loads; no free-port race."""
    def __init__(self, project, *, port=0, desktop_chat=False, **kwargs):
        self.app = create_app(project, **kwargs)
        self.auth_nonce = self.app.state.auth_nonce
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.bind(("127.0.0.1", port))
        self.socket.listen(128)
        self.port = self.socket.getsockname()[1]
        # Both the discovery ticket and the managed desktop services need Windows.
        # The UI continues to use its own ephemeral loopback nonce on macOS.
        if desktop_chat and os.name == "nt":
            self.app.state.service.manages_desktop_services = True
            self.app.state.desktop_chat = desktop_chat_bridge.DesktopPublication(self.port, self.app.state.chat_key)
        # pythonw (the desktop shortcut) has no stdout/stderr for isatty().
        config = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning",
                                access_log=False, use_colors=False,
                                loop="windows_http_loop:create_loop" if os.name == "nt" else "auto")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.socket]}, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def request_stop(self):
        try:
            if publication := getattr(self.app.state, "desktop_chat", None):
                publication.close()
        finally:
            self.server.should_exit = True
            self.app.state.service.shutdown()

    def stop(self):
        self.request_stop()
        if self.thread.is_alive():
            self.thread.join()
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
