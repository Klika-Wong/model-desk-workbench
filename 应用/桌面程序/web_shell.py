"""Local HTML workbench shell with a project-bound, read-only WebChannel bridge.

Boundaries:
- Only files below ``桌面程序/web_assets`` are loaded into the WebEngine view.
- File reads accept only validated relative paths within the bound project.
- Task/usage summaries are bounded read-only reads of the current project's
  connector database. File and memory mutations remain in the native workbench.
"""
from __future__ import annotations

import json
import logging
import hashlib
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from PySide6.QtCore import QFile, QIODevice, QObject, QThread, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMenu

LOGGER = logging.getLogger(__name__)

APP_DIR = Path(__file__).resolve().parent
ASSET_DIR = (APP_DIR / "web_assets").resolve()
PROTOTYPE_FILE = ASSET_DIR / "prototype_v5.html"
SHELL_JS_FILE = ASSET_DIR / "shell.js"
SHELL_CSS_FILE = ASSET_DIR / "shell.css"

CONNECTOR_DIR = ".workbench-connector"
CONNECTOR_DB = "exchange.sqlite3"


def _bound_read_path(project: Path, relative: str) -> Path:
    """Reject links, traversal and hardlinks before a project-local read."""
    path = Path(relative)
    if not project.is_dir() or any(_is_link(p) for p in (project, *project.parents)):
        raise ValueError("bound project unavailable")
    if not relative or len(relative) > 1024 or path.is_absolute() or path.drive:
        raise ValueError("invalid relative path")
    current = project
    for part in path.parts:
        if part in (".", "..") or ":" in part:
            raise ValueError("invalid relative path")
        current /= part
        if _is_link(current):
            raise ValueError("linked path refused")
    if not current.resolve().is_relative_to(project):
        raise ValueError("path outside project")
    if current.is_file() and current.stat().st_nlink > 1:
        raise ValueError("hardlinked file refused")
    return current


def _memory_page(project: Path, stage: str, search: str) -> dict[str, Any]:
    from memory_flow import DEFAULT_SETTINGS, MemoryFlow, _evidence_files

    if stage not in ("", "active", "captured", "candidate", "needs_review",
                     "discarded", "rejected", "superseded") or len(search) > 200:
        raise ValueError("invalid memory filter")

    class ReadOnlyMemoryFlow(MemoryFlow):
        # Reuse rebuild_index's projection/retention semantics, replacing every
        # initialization/index write with a read-only or in-memory operation.
        def _ensure_storage(self):
            _bound_read_path(project, ".workbench-memory/events")

        def _load_settings(self):
            path = _bound_read_path(project, ".workbench-memory/settings.json")
            settings = dict(DEFAULT_SETTINGS)
            if path.exists():
                if path.stat().st_size > 16384:
                    raise ValueError("settings too large")
                raw = json.loads(path.read_text(encoding="utf-8"))
                self._validate_settings(raw)
                settings.update(raw)
            return settings

        def _init_version_control(self):
            pass

        def _load_events(self):
            total = 0
            for count, path in enumerate(self.events_dir.glob("*.jsonl"), 1):
                _bound_read_path(project, path.relative_to(project).as_posix())
                total += path.stat().st_size
                if count > 100 or total > 8 * 1024 * 1024:
                    raise ValueError("memory event read limit exceeded")
            return super()._load_events()

        def _write_index(self, entries, reference_now):
            self.projected_entries = list(entries.values())
            return False

        def _evidence_review_reason(self, entry):
            for item in _evidence_files(entry.get("evidence")):
                try:
                    path = _bound_read_path(project, str(item.get("path") or ""))
                    if path.is_file() and path.stat().st_size > 8 * 1024 * 1024:
                        return "evidence_read_limit"
                except (ValueError, OSError):
                    return "invalid_evidence_path"
            return super()._evidence_review_reason(entry)

    flow = ReadOnlyMemoryFlow(project)
    summary = flow.rebuild_index()
    needle = search.strip().casefold()
    entries = [entry for entry in flow.projected_entries
               if (not stage or entry["stage"] == stage)
               and (not needle or needle in (entry["title"] + " " + entry["text"]).casefold())]
    entries.sort(key=lambda entry: (entry["last_active_at"], entry["seq"]), reverse=True)
    return {
        "ok": True, "counts": summary["counts"], "total": len(entries),
        "truncated": len(entries) > 100,
        "entries": [{**{key: str(entry.get(key) or "")[:200] for key in
                         ("entry_id", "stage", "kind", "title", "actor", "updated_at")},
                     "preview": str(entry.get("text") or entry.get("body") or "")[:500],
                     "pinned": bool(entry.get("pinned"))} for entry in entries[:100]],
    }


def _check_workspace_reads(project: Path, relative: str | None = None) -> None:
    """Preflight metadata and hardlinks also used by the existing tree API."""
    from workspace_tree import MAX_TREE_ENTRIES, _SKIP_DIRS, _is_safe_viewable_file

    _bound_read_path(project, ".workbench/tree-baseline.json")

    def rules(folder):
        _bound_read_path(project, (folder / ".workbench/rules.md").relative_to(project).as_posix())

    if relative is not None:
        target = _bound_read_path(project, relative)
        for folder in (target.parent, *target.parent.parents):
            if folder == project or project in folder.parents:
                rules(folder)
            if folder == project:
                break
        return

    count = 0

    def visit(folder, depth):
        nonlocal count
        rules(folder)
        if depth > 4 or count >= MAX_TREE_ENTRIES:
            return
        for path in sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold())):
            if count >= MAX_TREE_ENTRIES:
                break
            if _is_link(path):
                continue
            if path.is_dir() and path.name.casefold() not in _SKIP_DIRS:
                count += 1
                visit(path, depth + 1)
            elif path.is_file() and _is_safe_viewable_file(path.name):
                count += 1
                _bound_read_path(project, path.relative_to(project).as_posix())

    visit(project, 1)


def _read_qt_webchannel_js() -> str:
    """Read Qt's official QWebChannel client from the module resource."""
    resource = QFile(":/qtwebchannel/qwebchannel.js")
    if not resource.open(QIODevice.OpenModeFlag.ReadOnly):
        raise RuntimeError("Qt WebChannel JavaScript resource is unavailable")
    try:
        return bytes(resource.readAll()).decode("utf-8")
    finally:
        resource.close()


def _read_asset(path: Path) -> str:
    """Read a bundled shell asset and refuse paths outside web_assets."""
    resolved = path.resolve(strict=True)
    if ASSET_DIR not in resolved.parents:
        raise ValueError(f"asset outside web_assets: {resolved}")
    return resolved.read_text(encoding="utf-8")


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def _connector_db(project: Path) -> Path | None:
    directory = project / CONNECTOR_DIR
    database = directory / CONNECTOR_DB
    if _is_link(directory) or _is_link(database):
        return None
    return database


def _readonly_connection(database: Path) -> sqlite3.Connection:
    """Open an existing SQLite database in read-only mode."""
    uri = database.resolve(strict=True).as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=2.0)
    connection.row_factory = sqlite3.Row
    return connection


def _tasks_summary(project: Path) -> dict[str, Any]:
    database = _connector_db(project)
    if database is None or not database.is_file():
        return {
            "available": False,
            "total": None,
            "states": {},
            "note": "当前项目尚无本地任务库；Web 壳不会创建或写入任务数据。",
        }
    try:
        connection = _readonly_connection(database)
        try:
            rows = connection.execute(
                "SELECT state, COUNT(*) AS count FROM tasks GROUP BY state"
            ).fetchall()
        finally:
            connection.close()
        states = {str(row["state"]): int(row["count"]) for row in rows}
        return {
            "available": True,
            "total": sum(states.values()),
            "states": states,
            "note": "来自项目 connector 任务库的只读计数。",
        }
    except (sqlite3.Error, OSError):
        LOGGER.debug("task summary unavailable", exc_info=True)
        return {
            "available": False,
            "total": None,
            "states": {},
            "note": "任务台账暂不可读；请在原生工作台查看。",
        }


def _usage_summary(project: Path) -> dict[str, Any]:
    database = _connector_db(project)
    if database is None or not database.is_file():
        return {
            "available": False,
            "calls": None,
            "latest": None,
            "note": "当前项目尚无用调用台账；Web 壳不会创建或写入台账数据。",
        }
    try:
        connection = _readonly_connection(database)
        try:
            count = connection.execute(
                "SELECT COUNT(*) AS count FROM call_records"
            ).fetchone()["count"]
            latest_row = connection.execute(
                "SELECT recorded_at FROM call_records ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
        finally:
            connection.close()
        return {
            "available": True,
            "calls": int(count),
            "latest": latest_row["recorded_at"] if latest_row else None,
            "note": "仅统计已写入 call_records 的调用；不代表全量宿主调用。",
        }
    except (sqlite3.Error, OSError):
        LOGGER.debug("usage summary unavailable", exc_info=True)
        return {
            "available": False,
            "calls": None,
            "latest": None,
            "note": "用量台账尚未建立或暂不可读；请在原生用量日历查看。",
        }


def _memory_summary(project: Path) -> dict[str, Any]:
    """Read-only context-archive status via the public ContextArchive.status API.

    No model is called and no live OpenCode session is touched. Character counts
    are never presented as native tokens. Component/IO failures are visible.
    """
    try:
        from context_archive import ContextArchive
        status = ContextArchive(project).status()
        counts = status.get("tier_counts", {})
        return {
            "available": True,
            "tier_counts": {str(tier): int(counts.get(tier, 0)) for tier in range(4)},
            "total_blocks": int(status.get("total_blocks", 0)),
            "total_chars": int(status.get("total_chars", 0)),
            "token_quality": status.get("token_quality", "unknown"),
            "note": "上下文档案只读摘要；字符数不是原生 Token；请在原生记忆页查看原文。",
        }
    except Exception as exc:
        return {
            "available": False,
            "tier_counts": {str(tier): None for tier in range(4)},
            "total_blocks": None,
            "total_chars": None,
            "token_quality": "unknown",
            "note": f"上下文档案摘要暂不可读（{type(exc).__name__}）；请在原生记忆页查看。",
        }


def _model_pool_summary(project: Path) -> dict[str, Any]:
    """Read-only unified pool summary from this project's persisted pool file."""
    try:
        from model_pool import ModelPoolStore
        entries = ModelPoolStore(project).list_entries()
        by_host: dict[str, dict[str, int]] = {}
        for entry in entries:
            host = str(entry.get("host") or "unknown")
            cell = by_host.setdefault(host, {"total": 0, "enabled": 0})
            cell["total"] += 1
            if entry.get("enabled") is True:
                cell["enabled"] += 1
        ordered = [
            {"id": e.get("id"), "host": e.get("host"), "native_model": e.get("native_model"),
             "account_ref": e.get("account_ref"), "priority": e.get("priority"),
             "quota_status": e.get("quota_status", "unknown")}
            for e in ModelPoolStore(project).list_ordered_candidates()
        ]
        return {
            "available": True,
            "total": len(entries),
            "enabled": len(ordered),
            "by_host": by_host,
            "candidates": ordered[:20],
            "note": "统一模型池只读摘要；不触发任何模型调用或额度变更。",
        }
    except Exception as exc:
        return {
            "available": False,
            "total": None,
            "enabled": None,
            "by_host": {},
            "candidates": [],
            "note": f"模型池摘要暂不可读（{type(exc).__name__}）；请在原生协作池查看。",
        }


def _stages_summary(project: Path) -> dict[str, Any]:
    """Read-only stage-goal summary from this project's StageController."""
    try:
        from stage_controller import StageController
        controller = StageController(project)
        goals = controller.list_goals()
        states: dict[str, int] = {}
        for goal in goals:
            full = controller.get_goal(goal["goal_id"])
            for stage in full.get("stages", []):
                state = str(stage.get("state") or "unknown")
                states[state] = states.get(state, 0) + 1
        return {
            "available": True,
            "goals": len(goals),
            "stage_states": states,
            "note": "阶段目标只读摘要；提交后的独立验收状态以原生任务页为准。",
        }
    except Exception as exc:
        return {
            "available": False,
            "goals": None,
            "stage_states": {},
            "note": f"阶段摘要暂不可读（{type(exc).__name__}）；请在原生任务页查看。",
        }


HOST_EFFORT_OPTIONS: dict[str, list[str]] = {
    "codex": ["low", "medium", "high"],
    "opencode": ["low", "medium", "high", "xhigh"],
    "gemini": ["default"],
    "gemini-desktop": ["medium", "high"],
    "workbuddy": ["default", "high", "enabled"],
    "antigravity": ["low", "medium", "high"],
    "local": ["default"],
    "api": ["low", "medium", "high"],
}


def _host_availability() -> dict[str, dict[str, Any]]:
    local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local"))
    gemini_desktop = any((local_app / "Google" / "Gemini").glob("app-*/Gemini.exe"))
    from stage_executors import resolve_opencode_cli
    try:
        resolve_opencode_cli()
        opencode_installed = True
    except FileNotFoundError:
        opencode_installed = False
    return {
        "codex": {
            "installed": bool(shutil.which("codex.cmd") or shutil.which("codex")),
            "label": "Codex CLI",
            "efforts": HOST_EFFORT_OPTIONS["codex"],
        },
        "opencode": {
            "installed": opencode_installed,
            "label": "OpenCode CLI",
            "efforts": HOST_EFFORT_OPTIONS["opencode"],
        },
        "gemini": {
            "installed": bool(shutil.which("gemini.cmd") or shutil.which("gemini")),
            "label": "Gemini CLI",
            "efforts": HOST_EFFORT_OPTIONS["gemini"],
        },
        "gemini-desktop": {
            "installed": gemini_desktop,
            "label": "Gemini Windows 桌面端",
            "efforts": HOST_EFFORT_OPTIONS["gemini-desktop"],
        },
        "workbuddy": {
            "installed": True,
            "label": "WorkBuddy (Gateway/ACP)",
            "efforts": HOST_EFFORT_OPTIONS["workbuddy"],
        },
        "antigravity": {
            "installed": True,
            "label": "Antigravity (主脑/手动)",
            "efforts": HOST_EFFORT_OPTIONS["antigravity"],
        },
        "local": {
            "installed": bool(shutil.which("ollama") or shutil.which("ollama.exe")),
            "label": "Local (Ollama)",
            "efforts": HOST_EFFORT_OPTIONS["local"],
        },
    }


def _available_models_catalog(project: Path) -> list[dict[str, Any]]:
    from dispatch_policy import evaluate_dispatch
    from model_cards import ModelCardsStore
    from model_pool import ModelPoolStore

    host_info = _host_availability()
    cards = ModelCardsStore(project).list_cards()
    pool_entries = {e.get("id"): e for e in ModelPoolStore(project).list_entries()}
    results: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for card in cards:
        host = str(card.get("host") or "").strip().casefold()
        model = str(card.get("model") or "").strip()
        if not host or not model or (host, model) in seen:
            continue
        seen.add((host, model))
        efforts = list(HOST_EFFORT_OPTIONS.get(host, ["default", "medium", "high"]))
        default_effort = str(card.get("default_effort") or (efforts[0] if efforts else "medium"))
        if default_effort not in efforts and efforts:
            default_effort = efforts[0]
        decision = evaluate_dispatch(project, host=host, model=model, effort=default_effort)
        entry = pool_entries.get(card.get("id"), {})
        info = host_info.get(host, {"installed": False, "label": host, "efforts": efforts})
        results.append({
            "id": str(card.get("id") or f"{host}:{model}"),
            "host": host,
            "host_label": info["label"],
            "model": model,
            "tier": str(card.get("tier") or "standard"),
            "enabled": card.get("enabled") is True,
            "host_installed": bool(info["installed"]),
            "dispatch_allowed": bool(decision.get("allow")),
            "reason": str(decision.get("reason") or ""),
            "efforts": efforts,
            "default_effort": default_effort,
            "quota_status": str(entry.get("quota_status") or "unknown"),
        })
    return results


def _live_snapshot(project: Path) -> dict[str, Any]:
    models = _available_models_catalog(project)
    single_tasks: list[dict[str, Any]] = []
    usage_days: dict[str, int] = {}
    usage_hours: dict[int, dict[str, int]] = {}
    latest_date = ""

    database = _connector_db(project)
    if database is not None and database.is_file():
        try:
            conn = _readonly_connection(database)
            try:
                trows = conn.execute(
                    "SELECT task_id, title, state, updated_at FROM tasks ORDER BY updated_at DESC LIMIT 20"
                ).fetchall()
                single_tasks = [dict(r) for r in trows]

                drows = conn.execute(
                    "SELECT substr(recorded_at, 1, 10) AS day, COUNT(*) AS cnt FROM call_records GROUP BY day ORDER BY day DESC LIMIT 60"
                ).fetchall()
                for r in drows:
                    if r["day"]:
                        usage_days[str(r["day"])] = int(r["cnt"])
                if drows and drows[0]["day"]:
                    latest_date = str(drows[0]["day"])
                    hrows = conn.execute(
                        "SELECT substr(recorded_at, 12, 2) AS hr, host, COUNT(*) AS cnt FROM call_records WHERE substr(recorded_at, 1, 10)=? GROUP BY hr, host",
                        (latest_date,),
                    ).fetchall()
                    for r in hrows:
                        try:
                            hr = int(r["hr"])
                        except (TypeError, ValueError):
                            continue
                        bucket = usage_hours.setdefault(hr, {})
                        host_key = str(r["host"] or "unknown")
                        bucket[host_key] = bucket.get(host_key, 0) + int(r["cnt"])
            finally:
                conn.close()
        except (sqlite3.Error, OSError):
            LOGGER.debug("live snapshot db read failed", exc_info=True)

    stage_goals: list[dict[str, Any]] = []
    try:
        from stage_controller import StageController
        ctrl = StageController(project)
        for g in ctrl.list_goals()[:10]:
            full = ctrl.get_goal(g["goal_id"])
            dispatches = {d["dispatch_id"]: d for d in full.get("dispatches", [])}
            stages_out = []
            for s in full.get("stages", []):
                d = dispatches.get(s.get("active_dispatch_id"), {})
                stages_out.append({
                    "stage_id": s["stage_id"],
                    "title": s["title"],
                    "executor": s["executor"],
                    "model": s["model"],
                    "effort": s.get("effort", "medium"),
                    "state": s["state"],
                    "active_dispatch_id": s.get("active_dispatch_id") or "",
                    "expected_artifacts": s.get("expected_artifacts", []),
                    "handoff_sha256": s.get("handoff_sha256") or "",
                    "output": (d.get("output") or "")[:1200],
                    "error": d.get("error") or "",
                })
            stage_goals.append({
                "goal_id": full["goal_id"],
                "title": full["title"],
                "status": full["status"],
                "stages": stages_out,
            })
    except Exception:
        LOGGER.debug("stage goals snapshot unavailable", exc_info=True)

    return {
        "project": project.name or str(project),
        "generated_at": _iso_now(),
        "hosts": _host_availability(),
        "models": models,
        "single_tasks": single_tasks,
        "stage_goals": stage_goals,
        "usage_days": usage_days,
        "latest_usage_date": latest_date,
        "usage_hours": {str(k): v for k, v in usage_hours.items()},
    }


class WebSingleRunJob(QThread):
    completed = Signal(str)

    def __init__(self, project: Path, host: str, model: str, effort: str, prompt: str, parent=None):
        super().__init__(parent)
        self.project = project
        self.host = host
        self.model = model
        self.effort = effort
        self.prompt = prompt

    def run(self) -> None:
        try:
            import single_run
            session = single_run.SingleRunSession(
                self.project, host=self.host, model=self.model, effort=self.effort, prompt=self.prompt
            )
            res = session.run()
            if not isinstance(res, dict):
                res = {"started": False, "outcome": "failed", "error": "invalid result"}
            res["project_root"] = str(self.project)
        except Exception as exc:
            res = {"started": False, "outcome": "failed", "error": str(exc), "project_root": str(self.project)}
        self.completed.emit(json.dumps(res, ensure_ascii=False))


class WebStageRunJob(QThread):
    completed = Signal(str)

    def __init__(self, project: Path, goal_id: str, stage_id: str, parent=None):
        super().__init__(parent)
        self.project = project
        self.goal_id = goal_id
        self.stage_id = stage_id

    def run(self) -> None:
        try:
            from dispatch_policy import evaluate_dispatch
            from stage_controller import StageController
            import stage_executors

            runners = {
                "opencode": stage_executors.run_opencode_stage,
                "codex": stage_executors.run_codex_stage,
                "gemini": stage_executors.run_gemini_stage,
                "workbuddy": stage_executors.run_workbuddy_stage,
            }

            def runner(stage, handoff):
                decision = evaluate_dispatch(
                    self.project, host=stage["executor"], model=stage["model"], effort=stage.get("effort", "medium")
                )
                if not decision["allow"]:
                    return {"ok": False, "output": "", "error": decision["reason"]}
                fn = runners.get(stage["executor"])
                if not fn:
                    return {"ok": False, "output": "", "error": f"不支持在 Web 后台直接运行执行端：{stage['executor']}"}
                return fn(self.project, stage, handoff)

            res = StageController(self.project).run_stage_with_runner(
                self.goal_id, self.stage_id, uuid4().hex, runner)
            payload = {"ok": True, "goal_id": self.goal_id, "stage_id": self.stage_id, "result": res}
        except Exception as exc:
            payload = {"ok": False, "goal_id": self.goal_id, "stage_id": self.stage_id, "error": str(exc)}
        self.completed.emit(json.dumps(payload, ensure_ascii=False))


class LocalPage(QWebEnginePage):
    """A QWebEnginePage restricted to the bundled local prototype assets."""

    def __init__(self, profile: QWebEngineProfile, allowed_root: Path, parent=None):
        super().__init__(profile, parent)
        self.allowed_root = allowed_root.resolve()

    def _is_allowed_local_url(self, url: QUrl) -> bool:
        root = getattr(self, "allowed_root", None)
        if root is None or not url.isLocalFile():
            return False
        try:
            target = Path(url.toLocalFile()).resolve()
            target.relative_to(root)
        except (OSError, RuntimeError, ValueError):
            return False
        return True

    def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
        if url.isLocalFile():
            if not self._is_allowed_local_url(url):
                LOGGER.warning("blocked WebEngine navigation: %s", url.toString())
                return False
        elif url.scheme() not in ("about", "data", "blob"):
            LOGGER.warning("blocked WebEngine navigation: %s", url.toString())
            return False
        return super().acceptNavigationRequest(url, navigation_type, is_main_frame)

    def createWindow(self, _window_type):
        LOGGER.warning("blocked WebEngine new-window request")
        return None

    def featurePermissionRequested(self, security_origin, feature):
        self.setFeaturePermission(
            security_origin,
            feature,
            QWebEnginePage.PermissionPolicy.PermissionDeniedByUser,
        )

    def javaScriptConsoleMessage(self, level, message, line_number, source_id):
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            LOGGER.warning("WebEngine JS error %s:%s %s", source_id, line_number, message)


class WorkbenchBridge(QObject):
    """Project-bound WebChannel bridge exposing live status and gated dispatch."""

    singleRunCompleted = Signal(str)
    stageRunCompleted = Signal(str)
    projectChanged = Signal(str)
    jobsDrained = Signal()

    def __init__(self, project: Path, open_native: Callable[[], None], parent=None):
        super().__init__(parent)
        resolved = Path(project).resolve(strict=True)
        if not resolved.is_dir():
            raise ValueError("project must be a directory")
        self.project = resolved
        self._binding_id = uuid4().hex
        self._open_native = open_native
        self.closing = False
        self._single_job: WebSingleRunJob | None = None
        self._stage_job: WebStageRunJob | None = None
        self._desktop_prompts: dict[tuple[str, str, str, str], str] = {}

    @Slot(str, result=str)
    def selectProject(self, directory: str) -> str:
        # An empty argument means an explicit native directory selection, never cwd.
        if self._single_job is not None or self._stage_job is not None:
            return json.dumps({"ok": False, "error": "请等待当前后台运行结束后切换项目"})
        if not directory:
            directory = QFileDialog.getExistingDirectory(
                self.parent(), "选择已有项目目录", str(self.project))
            if not directory:
                return json.dumps({"ok": False, "cancelled": True})
        try:
            candidate = Path(directory)
            if not candidate.is_absolute():
                raise ValueError("请选择绝对路径的已有项目目录")
            candidate = candidate.resolve(strict=True)
            if not candidate.is_dir():
                raise ValueError("所选路径不是项目目录")
            # Check accessibility without creating a directory or project store.
            with os.scandir(candidate) as entries:
                next(entries, None)
            self.project = candidate
            self._binding_id = uuid4().hex
            self.projectChanged.emit(str(candidate))
            return json.dumps({"ok": True, "info": json.loads(self.projectInfo())}, ensure_ascii=False)
        except (OSError, ValueError, RuntimeError):
            return json.dumps({"ok": False, "error": "项目目录不存在或无法访问，请选择已有目录"})

    @Slot(result=str)
    def projectInfo(self) -> str:
        return json.dumps(
            {
                "schema": 1,
                "project": self.project.name or str(self.project),
                "source": "current-project",
                "project_root": str(self.project),
                "binding_id": self._binding_id,
                "bridge": "QWebChannel",
                "read_only": True,
                "native_entry": "openNativeWorkbench",
            },
            ensure_ascii=False,
        )

    @Slot(result=str)
    def projectSummary(self) -> str:
        return json.dumps(
            {
                "schema": 1,
                "project": self.project.name or str(self.project),
                "generated_at": _iso_now(),
                "source": "local-read-only",
                "demo_data": False,
                "tasks": _tasks_summary(self.project),
                "memory": _memory_summary(self.project),
                "usage": _usage_summary(self.project),
                "model_pool": _model_pool_summary(self.project),
                "stages": _stages_summary(self.project),
                "native_entries": {
                    "model_pool": "协作交互池",
                    "settings": "设置与更多",
                    "context_archive": "记忆架构 → 上下文档案",
                    "stages": "任务与阶段 → 协作阶段",
                },
                "warnings": [],
            },
            ensure_ascii=False,
        )

    @Slot()
    def openNativeWorkbench(self) -> None:
        self._open_native()

    @Slot(result=str)
    def workspaceTree(self) -> str:
        try:
            from workspace_tree import scan_workspace_tree
            _check_workspace_reads(self.project)
            result = scan_workspace_tree(self.project, max_depth=4)
            entries = []

            def collect(node, depth=0):
                if len(entries) >= 500:
                    return
                entries.append({"path": node["path"][:1024], "name": node["name"][:255],
                                "kind": node["kind"], "status": node.get("status", ""),
                                "depth": depth})
                for child in node.get("children", []):
                    collect(child, depth + 1)

            collect(result["tree"])
            return json.dumps({"ok": True, "entries": entries,
                               "tracking_mode": result["tracking_mode"],
                               "truncated": result["truncated"] or len(entries) >= 500,
                               "max_depth": 4}, ensure_ascii=False)
        except Exception:
            return json.dumps({"ok": False, "error": "目录读取失败：项目不可用或目录无法读取。"})

    @Slot(str, result=str)
    def workspaceFile(self, relative: str) -> str:
        try:
            from workspace_tree import MAX_VIEW_BYTES, read_workspace_file
            path = _bound_read_path(self.project, relative)
            _check_workspace_reads(self.project, relative)
            if path.stat().st_size > MAX_VIEW_BYTES:
                raise ValueError("file preview limit exceeded")
            result = read_workspace_file(self.project, relative)
            return json.dumps({"ok": True, "path": result["path"],
                               "status": result["status"], "size": result["size"],
                               "tracking_mode": result["tracking_mode"],
                               "content": result["content"][:65536],
                               "diff": result["diff"][:65536],
                               "truncated": len(result["content"]) > 65536 or
                                            len(result["diff"]) > 65536 or
                                            "[diff truncated]" in result["diff"]}, ensure_ascii=False)
        except Exception:
            return json.dumps({"ok": False, "error": "文件读取失败：文件不存在、路径或类型不允许、非 UTF-8 文本，或超过 64 KiB 预览上限。"})

    @Slot(str, str, result=str)
    def memoryPage(self, stage: str, search: str) -> str:
        try:
            return json.dumps(_memory_page(self.project, stage, search), ensure_ascii=False)
        except Exception:
            return json.dumps({"ok": False, "error": "记忆读取失败：存储不可用、事件或设置格式异常，或超过读取上限（100 个事件文件 / 8 MiB）。请重试或在原生工作台检查。"})

    @Slot(result=str)
    def availableModels(self) -> str:
        if not self.project.is_dir():
            return "[]"
        return json.dumps(_available_models_catalog(self.project), ensure_ascii=False)

    @Slot(str, str, result=str)
    def setModelCardEnabled(self, card_id: str, enabled_json: str) -> str:
        try:
            from model_cards import ModelCardsStore
            enabled = json.loads(enabled_json)
            if not isinstance(card_id, str) or not card_id.strip() or type(enabled) is not bool:
                raise ValueError("模型卡 ID 与开关值无效")
            store = ModelCardsStore(self.project)
            store.set_card_enabled(card_id, enabled)
            return json.dumps({"ok": True}, ensure_ascii=False)
        except (ValueError, KeyError, OSError) as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    @Slot(result=str)
    def openCodeCatalog(self) -> str:
        """Expose model identifiers from the installed CLI, never credentials."""
        try:
            from stage_executors import resolve_opencode_cli
            proc = subprocess.run(
                [resolve_opencode_cli(), "models"], cwd=str(self.project),
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0:
                raise ValueError("OpenCode 型号目录读取失败")
            models = [line.strip() for line in proc.stdout.splitlines()
                      if line.strip() and len(line.strip()) <= 200 and "/" in line]
            return json.dumps({"ok": True, "models": models[:500]}, ensure_ascii=False)
        except (FileNotFoundError, ValueError, OSError, subprocess.SubprocessError):
            return json.dumps({"ok": False, "error": "OpenCode CLI 型号目录不可用"}, ensure_ascii=False)

    @Slot(str, str, result=str)
    def addOpenCodeCard(self, model: str, effort: str) -> str:
        """Register only an explicitly selected model from the live CLI catalog."""
        try:
            from model_cards import ModelCardsStore
            import model_strength_switch as mss

            model = str(model or "").strip()
            effort = str(effort or "").strip()
            mss.build_switch_spec("opencode", "worker", model, effort)
            catalog = json.loads(self.openCodeCatalog())
            if not catalog.get("ok") or model not in catalog.get("models", []):
                raise ValueError("所选型号不在 OpenCode 当前目录中")
            store = ModelCardsStore(self.project)
            previous = next((c for c in store.list_cards()
                             if c.get("host") == "opencode" and c.get("model") == model), None)
            store.upsert_card({"id": previous["id"] if previous else "oc-" + hashlib.sha256(model.encode()).hexdigest()[:16],
                               "host": "opencode", "model": model, "tier": "standard",
                               "default_effort": effort, "enabled": True})
            return json.dumps({"ok": True}, ensure_ascii=False)
        except (ValueError, OSError, KeyError) as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    @Slot(result=str)
    def openCodeUsage(self) -> str:
        """Project-local observed usage; Google account balance is a separate source."""
        try:
            from stage_executors import resolve_opencode_cli
            proc = subprocess.run(
                [resolve_opencode_cli(), "stats", "--days", "30", "--project", ".",
                 "--models", "--cost", "--json"], cwd=str(self.project),
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0 or len(proc.stdout) > 2_000_000:
                raise ValueError("OpenCode 用量读取失败")
            data = json.loads(proc.stdout)
            rows = []
            for item in data.get("models", []):
                model = item.get("model") or {}
                rows.append({"model": str(model.get("providerID") or "") + "/" + str(model.get("id") or ""),
                             "variant": str(model.get("variant") or "default"),
                             "steps": item.get("steps"), "tokens": item.get("tokens"),
                             "estimated_cost": item.get("cost")})
            return json.dumps({"ok": True, "days": 30, "models": rows[:100]}, ensure_ascii=False)
        except (FileNotFoundError, ValueError, OSError, subprocess.SubprocessError):
            return json.dumps({"ok": False, "error": "OpenCode 本地用量不可用"}, ensure_ascii=False)

    @Slot(str, result=bool)
    def openGoogleUsage(self, page: str) -> bool:
        pages = {"usage": "https://aistudio.google.com/usage",
                 "rate": "https://aistudio.google.com/rate-limit",
                 "spend": "https://aistudio.google.com/spend"}
        url = pages.get(page)
        return bool(url and QDesktopServices.openUrl(QUrl(url)))

    @Slot(str, str, str, str, result=str)
    def modelSwitchSpec(self, role: str, host: str, model: str, effort: str) -> str:
        """Build a real script-backed plan for an enabled project model card."""
        try:
            from model_cards import ModelCardsStore
            from project_connector import Exchange
            import model_strength_switch as mss

            cards = ModelCardsStore(self.project).list_cards()
            if not any(c.get("host") == host and c.get("model") == model
                       and c.get("enabled") is True for c in cards):
                raise ValueError("当前项目没有启用该型号")
            sha = hashlib.sha256(json.dumps(
                Exchange(self.project).handoff_snapshot(), ensure_ascii=False,
                sort_keys=True).encode("utf-8")).hexdigest()
            spec = mss.build_switch_spec(host, role, model, effort, checkpoint_sha256=sha)
            return json.dumps({"ok": True, "spec": spec}, ensure_ascii=False)
        except (ValueError, OSError) as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    @Slot(result=str)
    def refreshWorkBuddyCatalog(self) -> str:
        try:
            from model_cards import ModelCardsStore, refresh_workbuddy_catalog_standalone
            store = ModelCardsStore(self.project)
            config = store.get_workbuddy_config()
            result = refresh_workbuddy_catalog_standalone(config["home"], config["profile"])
            store.save_workbuddy_catalog(result)
            return json.dumps({"ok": True, "models": store.list_refreshed_workbuddy_models()}, ensure_ascii=False)
        except (ValueError, OSError, KeyError) as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    @Slot(result=str)
    def liveSnapshot(self) -> str:
        if not self.project.is_dir():
            return "{}"
        return json.dumps(_live_snapshot(self.project), ensure_ascii=False)

    @Slot(str, str, str, str, result=str)
    def dispatchSingleTask(self, host: str, model: str, effort: str, prompt: str) -> str:
        if self.closing:
            return json.dumps({"accepted": False, "error": "窗口正在关闭"})
        if str(host or "").strip().casefold() == "gemini-desktop":
            return json.dumps({"accepted": False, "error": "Gemini Desktop 请新建协作阶段，使用人工交接"})
        clean_prompt = str(prompt or "").strip()
        if not clean_prompt:
            return json.dumps({"accepted": False, "error": "请输入指令内容"}, ensure_ascii=False)
        if self._single_job is not None:
            return json.dumps({"accepted": False, "error": "已有单次运行正在进行中"}, ensure_ascii=False)
        host_key = str(host or "").strip().casefold()
        model_key = str(model or "").strip()
        effort_key = str(effort or "medium").strip().casefold()
        try:
            from dispatch_policy import evaluate_dispatch
            import model_strength_switch as mss

            decision = evaluate_dispatch(self.project, host=host_key, model=model_key, effort=effort_key)
            if not decision.get("allow"):
                return json.dumps({"accepted": False, "error": decision.get("reason") or "派发门禁拦截"}, ensure_ascii=False)
            if host_key == "gemini":
                if effort_key != "default":
                    raise ValueError("Gemini CLI 仅支持默认思考档次")
            else:
                mss.build_switch_spec(host_key, "worker", model_key, effort_key)
        except Exception as exc:
            return json.dumps({"accepted": False, "error": str(exc)}, ensure_ascii=False)

        job = WebSingleRunJob(self.project, host_key, model_key, effort_key, clean_prompt, self)
        self._single_job = job
        job.completed.connect(self._on_single_done)
        job.finished.connect(self._job_finished)
        job.finished.connect(job.deleteLater)
        job.start()
        return json.dumps({"accepted": True, "host": host_key, "model": model_key, "effort": effort_key}, ensure_ascii=False)

    def _on_single_done(self, payload: str) -> None:
        result = json.loads(payload)
        result["binding_id"] = self._binding_id
        self.singleRunCompleted.emit(json.dumps(result, ensure_ascii=False))

    @Slot(str, str, str, str, str, str, result=str)
    def createStageGoal(self, title: str, host: str, model: str, effort: str, prompt: str, expected_artifact: str) -> str:
        clean_title = str(title or "").strip()
        clean_prompt = str(prompt or "").strip()
        if not clean_title or not clean_prompt:
            return json.dumps({"ok": False, "error": "目标标题与阶段说明不能为空"}, ensure_ascii=False)
        host_key = str(host or "").strip().casefold()
        model_key = str(model or "").strip()
        effort_key = str(effort or "medium").strip().casefold()
        artifact = str(expected_artifact or "").strip() or ".workbench/stage-outputs/web_stage.md"
        try:
            from stage_controller import StageController
            goal_id = f"goal-{uuid4().hex[:12]}"
            goal = StageController(self.project).create_goal(
                goal_id,
                clean_title,
                [{
                    "stage_id": "s1",
                    "title": f"{clean_title} · 阶段一",
                    "depends_on": None,
                    "executor": host_key,
                    "model": model_key,
                    "effort": effort_key,
                    "prompt": clean_prompt,
                    "expected_artifacts": [artifact],
                }],
            )
            return json.dumps({"ok": True, "goal": goal}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    @Slot(str, str, result=str)
    def runStage(self, goal_id: str, stage_id: str) -> str:
        if self.closing:
            return json.dumps({"accepted": False, "error": "窗口正在关闭"})
        if self._stage_job is not None:
            return json.dumps({"accepted": False, "error": "已有协作阶段正在运行"}, ensure_ascii=False)
        try:
            from dispatch_policy import evaluate_dispatch
            from stage_controller import StageController

            goal = StageController(self.project).get_goal(goal_id)
            stage = next((s for s in goal.get("stages", []) if s["stage_id"] == stage_id), None)
            if not stage:
                return json.dumps({"accepted": False, "error": "未找到目标阶段"}, ensure_ascii=False)
            decision = evaluate_dispatch(
                self.project, host=stage["executor"], model=stage["model"], effort=stage.get("effort", "medium")
            )
            if not decision.get("allow"):
                return json.dumps({"accepted": False, "error": decision.get("reason") or "派发门禁拦截"}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"accepted": False, "error": str(exc)}, ensure_ascii=False)

        if stage["executor"] == "gemini-desktop":
            return self._start_desktop_stage(goal_id, stage)

        job = WebStageRunJob(self.project, goal_id, stage_id, self)
        self._stage_job = job
        job.completed.connect(self._on_stage_done)
        job.finished.connect(self._job_finished)
        job.finished.connect(job.deleteLater)
        job.start()
        return json.dumps({"accepted": True, "goal_id": goal_id, "stage_id": stage_id}, ensure_ascii=False)

    def _start_desktop_stage(self, goal_id: str, stage: dict) -> str:
        from panels_stages import _find_gemini_desktop_exe
        from stage_controller import StageController
        import stage_executors

        controller = StageController(self.project)
        claim = None
        try:
            exe = _find_gemini_desktop_exe()
            if exe is None:
                raise ValueError("未找到已安装的 Gemini 桌面应用")
            context = stage_executors.load_stage_context(self.project, goal_id, stage["stage_id"])
            if context:
                stage_executors.validate_stage_context(self.project, context)
            claim = controller.acquire_dispatch(goal_id, stage["stage_id"], uuid4().hex)
            if not claim["acquired"]:
                raise ValueError("该阶段已有运行记录")
            prompt, _audit = stage_executors.prepare_stage_prompt(
                self.project, claim["stage"], claim["upstream_handoff"])
            key = (str(self.project), goal_id, stage["stage_id"], claim["dispatch_id"])
            self._desktop_prompts[key] = prompt
            QApplication.clipboard().setText(prompt)
            os.startfile(str(exe))
            return json.dumps({"accepted": True, "manual": True,
                               "message": "阶段提示及交接已复制并打开 Gemini；请粘贴发送，再提交完整回复。Token 用量未知。"}, ensure_ascii=False)
        except Exception as exc:
            if claim and claim.get("acquired"):
                controller.complete_dispatch(goal_id, stage["stage_id"], claim["dispatch_id"],
                                             ok=False, error=str(exc))
            return json.dumps({"accepted": False, "error": str(exc)}, ensure_ascii=False)

    @Slot(str, str, str, str, result=str)
    def submitDesktopResponse(self, goal_id: str, stage_id: str, dispatch_id: str, response: str) -> str:
        try:
            from stage_controller import StageController
            controller = StageController(self.project)
            stage = next(s for s in controller.get_goal(goal_id)["stages"] if s["stage_id"] == stage_id)
            if (stage["executor"] != "gemini-desktop" or stage["state"] != "in_flight"
                    or not dispatch_id or stage["active_dispatch_id"] != dispatch_id):
                raise ValueError("该 Gemini Desktop 阶段已不在等待回复，请刷新")
            text = str(response or "").strip()
            key = (str(self.project), goal_id, stage_id, dispatch_id)
            expected = self._desktop_prompts.get(key, "")
            if not text:
                raise ValueError("请粘贴 Gemini 的完整回复")
            if expected and text == expected.strip():
                raise ValueError("当前内容是阶段提示词，请粘贴 Gemini 的实际回复")
            result = controller.complete_dispatch(
                goal_id, stage_id, dispatch_id, ok=True, output=text,
                usage={"input_tokens": None, "output_tokens": None})
            self._desktop_prompts.pop(key, None)
            return json.dumps({"ok": True, "stage": result}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    def _on_stage_done(self, payload: str) -> None:
        result = json.loads(payload)
        result["binding_id"] = self._binding_id
        self.stageRunCompleted.emit(json.dumps(result, ensure_ascii=False))

    @Slot()
    def _job_finished(self) -> None:
        job = self.sender()
        job.wait()
        if job is self._single_job:
            self._single_job = None
        if job is self._stage_job:
            self._stage_job = None
        if self.closing and self._single_job is None and self._stage_job is None:
            self.jobsDrained.emit()

    @Slot(str, str, str, result=str)
    def acceptStage(self, goal_id: str, stage_id: str, artifact_paths_text: str) -> str:
        paths = [p.strip() for p in str(artifact_paths_text or "").splitlines() if p.strip()]
        if not paths:
            return json.dumps({"ok": False, "error": "请填写至少一个已核对的项目内产物路径"}, ensure_ascii=False)
        try:
            from stage_controller import StageController
            stage = StageController(self.project).accept_stage(
                goal_id, stage_id, "user", paths, notes="Web 工作台人工确认验收"
            )
            return json.dumps({"ok": True, "stage": stage}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    @Slot(str, str, str, result=str)
    def rejectStage(self, goal_id: str, stage_id: str, reason: str) -> str:
        try:
            from stage_controller import StageController
            controller = StageController(self.project)
            current = next(s for s in controller.get_goal(goal_id)["stages"] if s["stage_id"] == stage_id)
            stage = controller.reject_stage(
                goal_id, stage_id, current["active_dispatch_id"], "user",
                str(reason or "").strip() or "Web 工作台退回")
            return json.dumps({"ok": True, "stage": stage}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    @Slot(str, str, str, str, result=str)
    def buildAndSaveBrainPlan(self, role: str, host: str, model: str, effort: str) -> str:
        role_key = "brain" if role == "brain" else "worker"
        host_key = str(host or "").strip().casefold()
        model_key = str(model or "").strip()
        effort_key = str(effort or "medium").strip().casefold()
        try:
            from project_connector import Exchange
            from model_cards import ModelCardsStore
            from model_pool import ModelPoolStore
            import model_strength_switch as mss

            sha = hashlib.sha256(
                json.dumps(Exchange(self.project).handoff_snapshot(), ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            spec = mss.build_switch_spec(host_key, role_key, model_key, effort_key, checkpoint_sha256=sha)
            ModelCardsStore(self.project).upsert_card({
                "id": f"selected-{host_key}",
                "host": host_key,
                "model": model_key,
                "tier": "standard",
                "default_effort": effort_key,
                "enabled": True,
            })
            ModelPoolStore(self.project).upsert_entry({
                "id": f"selected-{host_key}",
                "host": host_key,
                "native_model": model_key,
                "account_ref": "unspecified",
                "enabled": True,
                "priority": 0,
                "capabilities": {"effort_options": [effort_key]},
                "quota_status": "unknown",
                "quota_source": "unspecified",
                "quota_updated_at": "",
            })
            return json.dumps({"ok": True, "spec": spec}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)


class WebShellWindow(QMainWindow):
    """QMainWindow hosting the local v5 prototype and the read-only bridge."""

    def __init__(self, project: Path, native_factory: Callable[[Path], Any]):
        super().__init__()
        self.project = Path(project).resolve(strict=True)
        if not self.project.is_dir():
            raise ValueError("project must be a directory")
        if not PROTOTYPE_FILE.is_file():
            raise FileNotFoundError(f"missing prototype asset: {PROTOTYPE_FILE}")
        self.native_factory = native_factory
        self.native_window: Any | None = None
        self._native_windows: dict[Path, Any] = {}
        self._load_generation = 0

        self.setWindowTitle(f"个人中台 · {self.project.name or 'WebEngine'}")
        icon_path = APP_DIR / "app.ico"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1280, 820)

        # Off-the-record profile: no disk cache, cookies or shell history.
        self.profile = QWebEngineProfile(self)
        self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
        self.profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies
        )
        self.profile.downloadRequested.connect(self._deny_download)

        self.view = QWebEngineView(self)
        self.page = LocalPage(self.profile, ASSET_DIR, self.view)
        self.view.setPage(self.page)
        self._configure_page()

        self.channel = QWebChannel(self.page)
        self.bridge = WorkbenchBridge(self.project, self.open_native_workbench, self)
        self.bridge.projectChanged.connect(self._on_project_changed)
        self.bridge.jobsDrained.connect(self.close, Qt.ConnectionType.QueuedConnection)
        self.channel.registerObject("workbench", self.bridge)
        self.page.setWebChannel(self.channel)
        self.page.setBackgroundColor(QColor("#f5f6f8"))
        self.setCentralWidget(self.view)

        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._show_context_menu)
        QShortcut(QKeySequence("Ctrl+Shift+N"), self, activated=self.open_native_workbench)

        self.view.loadFinished.connect(self._on_load_finished)
        self.view.load(QUrl.fromLocalFile(str(PROTOTYPE_FILE)))

    def _configure_page(self) -> None:
        settings = self.page.settings()
        for attribute, enabled in (
            (QWebEngineSettings.WebAttribute.JavascriptEnabled, True),
            (QWebEngineSettings.WebAttribute.LocalStorageEnabled, True),
            (QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False),
            (QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False),
            (QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False),
            (QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, False),
            (QWebEngineSettings.WebAttribute.JavascriptCanPaste, False),
            (QWebEngineSettings.WebAttribute.PluginsEnabled, False),
            (QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, False),
            (QWebEngineSettings.WebAttribute.PdfViewerEnabled, False),
            (QWebEngineSettings.WebAttribute.ScreenCaptureEnabled, False),
            (QWebEngineSettings.WebAttribute.AllowWindowActivationFromJavaScript, False),
            (QWebEngineSettings.WebAttribute.NavigateOnDropEnabled, False),
            (QWebEngineSettings.WebAttribute.AllowRunningInsecureContent, False),
            (QWebEngineSettings.WebAttribute.HyperlinkAuditingEnabled, False),
            (QWebEngineSettings.WebAttribute.DnsPrefetchEnabled, False),
            (QWebEngineSettings.WebAttribute.WebRTCPublicInterfacesOnly, True),
        ):
            settings.setAttribute(attribute, enabled)

    def _on_load_finished(self, ok: bool) -> None:
        if not ok:
            LOGGER.error("prototype failed to load: %s", self.view.url().toString())
            return
        self._load_generation += 1
        generation = self._load_generation
        try:
            channel_js = _read_qt_webchannel_js()
            shell_css = _read_asset(SHELL_CSS_FILE)
            shell_js = _read_asset(SHELL_JS_FILE)
        except (OSError, RuntimeError, ValueError):
            LOGGER.exception("failed to read WebEngine shell assets")
            return

        css_js = (
            "(() => {"
            "const id='workbench-shell-style';"
            "const old=document.getElementById(id);"
            "if(old)old.remove();"
            "const style=document.createElement('style');"
            "style.id=id;"
            f"style.textContent={json.dumps(shell_css, ensure_ascii=False)};"
            "document.head.appendChild(style);"
            "})();"
        )

        def after_channel(_result=None):
            if generation != self._load_generation:
                return
            self.page.runJavaScript(css_js, lambda _css_result=None: inject_shell())

        def inject_shell():
            if generation != self._load_generation:
                return
            self.page.runJavaScript(shell_js, lambda _js_result=None: None)

        self.page.runJavaScript(channel_js, after_channel)

    def _show_context_menu(self, position) -> None:
        menu: QMenu = self.view.createStandardContextMenu()
        menu.addSeparator()
        native_action = menu.addAction("打开原生工作台")
        native_action.triggered.connect(self.open_native_workbench)
        reload_action = menu.addAction("刷新原型页面")
        reload_action.triggered.connect(self.view.reload)
        menu.exec(self.view.mapToGlobal(position))
        menu.deleteLater()

    def _deny_download(self, item) -> None:
        item.cancel()

    def _on_project_changed(self, directory: str) -> None:
        self.project = Path(directory)
        self.setWindowTitle(f"个人中台 · {self.project.name}")

    def open_native_workbench(self) -> None:
        self.project = self.bridge.project
        self.native_window = self._native_windows.get(self.project)
        if self.native_window is None:
            self.native_window = self.native_factory(self.project)
            if self.native_window is None:
                raise RuntimeError("native workbench factory returned no window")
            self._native_windows[self.project] = self.native_window
            try:
                self.native_window.destroyed.connect(self._on_native_destroyed)
            except (AttributeError, RuntimeError):
                pass
        self.native_window.show()
        self.native_window.raise_()
        self.native_window.activateWindow()

    def _on_native_destroyed(self, *_args) -> None:
        self._native_windows = {root: win for root, win in self._native_windows.items()
                                if win is not self.sender()}
        if self.native_window is self.sender():
            self.native_window = None

    def closeEvent(self, event) -> None:
        for native in list(self._native_windows.values()):
            if native.isVisible():
                native.close()
                if native.isVisible():
                    event.ignore()
                    return
        if self.bridge._single_job is not None or self.bridge._stage_job is not None:
            self.bridge.closing = True
            self.setWindowTitle("正在等待后台任务完成后关闭")
            self.setEnabled(False)
            event.ignore()
            return
        super().closeEvent(event)
