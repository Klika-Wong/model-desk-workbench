"""V6 project-bound state, compatibility projections and measured dispatch gate."""
from __future__ import annotations

from contextlib import contextmanager, closing
from datetime import datetime, timedelta, timezone
import calendar
import os
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import shutil
import sqlite3
import threading
import time
from concurrent.futures import Future, TimeoutError as FutureTimeout
import uuid
from weakref import WeakValueDictionary

from call_ledger import CallLedger, undispatched
from context_archive import ContextArchive
from dispatch_policy import _is_explicitly_free
from memory_flow import MemoryFlow, _unlinked, _validated_project
from model_cards import DEFAULT_WORKFLOW, ModelCardsStore
from model_pool import ModelPoolStore
from pool_files import PoolBusy, check_db, pool_guard, recover_projection

ZONE = timezone(timedelta(hours=8))
EFFORTS = {"codex": ["low", "medium", "high", "xhigh"],
           "opencode": ["low", "medium", "high", "xhigh", "max"],
           "gemini": ["default"], "claude": ["default"], "workbuddy": ["default", "high", "enabled"],
           "local": ["default"]}
METRICS = ["output_tokens", "input_tokens", "reasoning_tokens",
           "cache_read_tokens", "requests", "duration_ms"]
_LOCKS = WeakValueDictionary()
_LOCK_GUARD = threading.Lock()


def now():
    return datetime.now(ZONE).isoformat()


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(value):
    return hashlib.sha256((value if isinstance(value, str) else dumps(value)).encode("utf-8")).hexdigest()


def dependencies(stage):
    value = stage.get("depends_on")
    return [] if not value else [value] if isinstance(value, str) else list(value)


def safe_relative(root, value):
    p, w = Path(str(value)), PureWindowsPath(str(value))
    if not str(value) or p.is_absolute() or w.drive or w.root or ".." in p.parts or ".." in w.parts:
        raise ValueError("路径必须位于项目内")
    target = Path(root) / p
    _unlinked(target)
    if not target.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError("路径超出项目")
    return target


class V6Store:
    def __init__(self, project, *, hosts_override=None, resume=False):
        self.project = _validated_project(project)
        with _LOCK_GUARD:
            self.lock = _LOCKS.setdefault(str(self.project).casefold(), threading.RLock())
        self.directory = self.project / ".workbench-connector"
        self.path = self.directory / "v6_workbench.sqlite3"
        self.hosts_override = hosts_override
        for name in (".workbench", ".workbench-connector", ".workbench-memory"):
            _unlinked(self.project / name)
        self.directory.mkdir(exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS v6_runs (
                    run_id TEXT PRIMARY KEY, state TEXT NOT NULL, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS v6_stages (
                    run_id TEXT NOT NULL REFERENCES v6_runs(run_id), stage_id TEXT NOT NULL,
                    seq INTEGER NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL,
                    PRIMARY KEY(run_id,stage_id));
                CREATE TABLE IF NOT EXISTS v6_examples (
                    run_id TEXT NOT NULL REFERENCES v6_runs(run_id) ON DELETE CASCADE, stage_id TEXT NOT NULL,
                    steps TEXT NOT NULL, delivered INTEGER NOT NULL, PRIMARY KEY(run_id,stage_id));
                CREATE TABLE IF NOT EXISTS v6_kv (key TEXT PRIMARY KEY, data TEXT NOT NULL);
            """)
            from task_dialogue import SCHEMA
            db.execute(SCHEMA)
            db.execute("""CREATE TABLE IF NOT EXISTS dialogue_submissions(
                id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, turn_id TEXT NOT NULL UNIQUE)""")
        with self.connect(write=True) as db:
            turn_columns = {r[1] for r in db.execute('PRAGMA table_info(task_dialogue_turns)')}
            if "steps" not in turn_columns:
                db.execute("ALTER TABLE task_dialogue_turns ADD COLUMN steps TEXT")
            if "context_metrics" not in turn_columns:
                db.execute("ALTER TABLE task_dialogue_turns ADD COLUMN context_metrics TEXT")
            if "actual_model" not in turn_columns:
                db.execute("ALTER TABLE task_dialogue_turns ADD COLUMN actual_model TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS dialogue_by_stage ON task_dialogue_turns(task,host,role,seq)")
            # History spans roles. Keep keyset pagination ordered without sorting stage records.
            db.execute("CREATE INDEX IF NOT EXISTS dialogue_by_history ON task_dialogue_turns(task,host,seq)")
            if 'activity_at' not in turn_columns:
                db.execute("ALTER TABLE task_dialogue_turns ADD COLUMN activity_at TEXT")
                db.execute("UPDATE task_dialogue_turns SET activity_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')")
            db.execute("CREATE TRIGGER IF NOT EXISTS history_dialogue_insert AFTER INSERT ON task_dialogue_turns BEGIN "
                       "UPDATE task_dialogue_turns SET activity_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=new.id; END")
            db.execute("CREATE TRIGGER IF NOT EXISTS history_dialogue_finish AFTER UPDATE OF status ON task_dialogue_turns BEGIN "
                       "UPDATE task_dialogue_turns SET activity_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=new.id; END")
            db.execute("CREATE TABLE IF NOT EXISTS history_pruned_profiles(key TEXT PRIMARY KEY,ended TEXT NOT NULL)")
            db.execute("""CREATE TRIGGER IF NOT EXISTS history_skip_expired_profile BEFORE INSERT ON v6_kv
                WHEN new.key GLOB 'benefit_native_v1:*' AND julianday(json_extract(new.data,'$.end'))<=
                (SELECT julianday(ended) FROM history_pruned_profiles WHERE key=new.key)
                BEGIN SELECT raise(IGNORE); END""")
        for name in ("models.json", "workflow.json", "workbuddy.json", "model_pool.json"):
            _unlinked(self.project / ".workbench" / name)
        self.cards = ModelCardsStore(self.project, initialize=False)
        self._defaults_ready = False
        self.models = ModelPoolStore(self.project)
        self.ledger = CallLedger(self.project)
        self.memory = MemoryFlow(self.project, resume=resume)
        self.archive = ContextArchive(self.memory)
        self._probe_lock = threading.Lock()
        self._probe = None
        self._last_hosts = {host: dict(installed=None, label=host, efforts=efforts)
                            for host, efforts in EFFORTS.items()}
        self._hosts_at = 0.0
        # A newly opened reader can use the previous publication even if another process is writing.
        try:
            with self.pool_guard(wait=False):
                self._display_inputs()
        except PoolBusy:
            pass

    @contextmanager
    def pool_guard(self, *, wait=True):
        with pool_guard(self.project, wait=wait):
            if not self._defaults_ready:
                self.cards._ensure_defaults()
                self._defaults_ready = True
            yield

    @contextmanager
    def connect(self, *, write=False):
        with self.lock:
            check_db(self.path)
            db = sqlite3.connect(self.path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA foreign_keys=ON")
                if write:
                    db.execute("BEGIN IMMEDIATE")
                with db:
                    yield db
            finally:
                db.close()

    def get_value(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT data FROM v6_kv WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_value(self, key, value):
        with self.connect(write=True) as db:
            db.execute("INSERT OR REPLACE INTO v6_kv VALUES (?,?)", (key, dumps(value)))

    def usage_model_slots(self, models):
        """Keep each observed model's palette assignment across projects, years and clients."""
        with self.connect(write=True) as db:
            row = db.execute("SELECT data FROM v6_kv WHERE key='usage_model_slots'").fetchone()
            slots = json.loads(row[0]) if row else {}
            missing = sorted(set(models).difference(slots))
            for model in missing:
                slots[model] = len(slots)
            if missing:
                db.execute("INSERT OR REPLACE INTO v6_kv VALUES ('usage_model_slots',?)", (dumps(slots),))
        return {model: slots[model] for model in models}

    def _pool_inputs(self):
        return dict(entries=self._entries(), settings=self.cards.get_workflow_settings())

    def _display_inputs(self):
        view = self._pool_inputs()
        if self.get_value("pool_view") != view:
            self.set_value("pool_view", view)
        return view

    def _commit_pool_view(self):
        view = self._pool_inputs()
        with self.connect(write=True) as db:
            db.execute("INSERT OR REPLACE INTO v6_kv VALUES ('pool_view',?)", (dumps(view),))
            db.execute("DELETE FROM v6_kv WHERE key='pool_undo'")
        return view

    def upsert_model(self, data):
        with self.pool_guard():
            view = self._write_model(data)
        return self._render_pool(view, self.hosts())

    def _write_model(self, data):
        allowed = {"id", "host", "model", "tier", "default_effort", "account_ref",
                   "priority", "enabled", "quota_status", "quota_source", "quota_updated_at"}
        if not isinstance(data, dict) or set(data) - allowed:
            raise ValueError("模型池字段不合法")
        entries = self._entries()
        identity_match = next((e["id"] for e in entries if (e["host"], e["model"], e.get("account_ref", "default")) ==
                               (data.get("host"), data.get("model"), data.get("account_ref", "default"))), None)
        cid = str(data.get("id") or identity_match or digest([data.get("host"), data.get("model"), data.get("account_ref")])[:20])
        old = next((e for e in entries if e["id"] == cid), {})
        card = {k: data.get(k, old.get(k, default)) for k, default in (
            ("host", ""), ("model", ""), ("tier", "standard"),
            ("default_effort", "medium"), ("enabled", True))}
        card["id"] = cid
        if card["host"] not in EFFORTS:
            raise ValueError("不支持的宿主")
        entry = dict(id=cid, host=card["host"], native_model=card["model"],
                     enabled=card["enabled"])
        for key, default in (("account_ref", "default"), ("priority", 10),
                             ("quota_status", "unknown"), ("quota_source", "manual"),
                             ("quota_updated_at", now())):
            entry[key] = data.get(key, old.get(key, default))
        before = {p.name: p.read_text(encoding="utf-8") if p.exists() else None
                  for p in (self.cards.models_file, self.models.pool_file)}
        self.set_value("pool_undo", before)
        try:
            self.models.upsert_entry(entry)
            self.cards.upsert_card(card)
            return self._commit_pool_view()
        except Exception:
            recover_projection(self.project)
            raise

    def _host_probe(self, fresh):
        # Join a scan already in progress. Only display callers may reuse a recently finished scan.
        with self._probe_lock:
            if self._probe is not None and (not self._probe.done() or
                    (not fresh and time.monotonic() - self._hosts_at < 2)):
                return self._probe
            future = self._probe = Future()
            def scan():
                try:
                    hosts = self._detect_hosts()
                except Exception as exc:
                    future.set_exception(exc)
                else:
                    with self._probe_lock:
                        self._last_hosts = hosts
                        self._hosts_at = time.monotonic()
                    future.set_result(hosts)
            threading.Thread(target=scan, daemon=True, name="workbench-host-probe").start()
            return future

    def hosts(self):
        if self.hosts_override is not None:
            return self._detect_hosts()
        return self._host_probe(fresh=True).result()

    def _detect_hosts(self):
        if self.hosts_override is not None:
            return {h: dict(installed=bool(self.hosts_override.get(h)),
                            label=h, efforts=efforts) for h, efforts in EFFORTS.items()}
        from stage_executors import resolve_opencode_cli
        try:
            oc = bool(resolve_opencode_cli())
        except FileNotFoundError:
            oc = False
        from workbuddy_executor import installation_layout
        try:
            cfg = self.cards.get_workbuddy_config()
        except FileNotFoundError:
            cfg = {}  # First project open can coincide with another process creating defaults.
        try:
            installation_layout(cfg.get("home", ""))
            wb_installed = True
        except (OSError, ValueError):
            wb_installed = False
        import codex_cli
        installed = {"codex": bool(codex_cli.executable()),
                     "claude": bool(shutil.which("claude.exe") or shutil.which("claude.cmd") or shutil.which("claude")),
                     "opencode": oc, "gemini": bool(shutil.which("gemini.cmd") or shutil.which("gemini")),
                     "workbuddy": wb_installed,
                     "local": bool(shutil.which("ollama"))}
        labels = {"codex": "Codex CLI", "opencode": "OpenCode CLI", "claude": "Claude Code", "gemini": "Gemini CLI",
                  "workbuddy": "WorkBuddy ACP", "local": "Local 7B (Ollama)"}
        result = {h: dict(installed=installed[h], label=labels[h], efforts=e) for h, e in EFFORTS.items()}
        from offline_model import BIN
        if os.name == "nt" and (BIN / "llama-completion.exe").is_file():
            result["local"].update(ollama_installed=installed["local"], installed=True, label="Local · Ollama / GGUF")
        return result

    @staticmethod
    def _installed(hosts, host, model):
        from offline_model import is_offline, available
        if is_offline(host, model):
            return available(model)
        info = hosts.get(host, {})
        return info.get("ollama_installed", info.get("installed"))

    def today_usage(self):
        count, tokens = 0, 0
        midnight = datetime.now(ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
        for call in self.ledger.calls_between(midnight, midnight + timedelta(days=1)):
            result = call.get("result") or {}
            if undispatched(result):
                continue
            observations = result.get("observations", [])
            # A started invocation is an actual call even if native tokens are absent.
            if call["metadata"].get("record_origin") != "opencode-stats-summary":
                count += 1
            tokens += sum(o["value"] for o in observations if o["quality"] == "actual"
                          and o["metric"] in ("input_tokens", "output_tokens") and o["value"] is not None)
        return dict(today_calls_actual=count, today_tokens_actual=tokens)

    def require_task_boundary(self, limits):
        # Read the current project policy even for old runs and previously queued work.
        with self.pool_guard():
            required = self.cards.get_workflow_settings()["v6_only_isolated"]
        if required and not limits.get("process_isolation"):
            raise ValueError("此项目仅允许隔离模型任务，请选择本机 gguf/ 型号")

    def workflow(self):
        with self.pool_guard():
            return dict(self.cards.get_workflow_settings(), **self.today_usage())

    def save_workflow(self, data):
        with self.pool_guard():
            path = self.cards.workflow_file
            _unlinked(path)
            self.set_value("pool_undo", {path.name: path.read_text(encoding="utf-8")})
            try:
                settings = self.cards.save_workflow_settings(data)
                self._commit_pool_view()
            except Exception:
                recover_projection(self.project)
                raise
        return dict(settings, **self.today_usage())

    def _entries(self):
        for path in (self.cards.models_file, self.models.pool_file):
            _unlinked(path)
        cards = {e["id"]: dict(e) for e in self.cards.list_cards()}
        for entry in self.models.list_entries():
            item = cards.setdefault(entry["id"], {"tier": "standard", "default_effort": "medium"})
            item.update(entry)
            item["model"] = entry["native_model"]
        return list(cards.values())

    def list_ordered_candidates(self, host=None):
        """Router adapter includes legacy cards as well as explicit pool entries."""
        with self.pool_guard():
            return sorted([dict(e, native_model=e["model"], account_ref=e.get("account_ref", "default"))
                           for e in self._entries() if e.get("enabled") and (host is None or e["host"] == host)],
                          key=lambda e: (-e.get("priority", 10), e["id"]))

    def upsert_entry(self, entry):
        """Quota observations from pool_router use the same dual-store transaction."""
        with self.pool_guard():
            old = next((e for e in self._entries() if e["id"] == entry["id"]), None)
            if not old:
                raise ValueError("模型池条目不存在")
            data = {k: v for k, v in entry.items() if k in
                    ("id", "enabled", "priority", "account_ref", "quota_status", "quota_source", "quota_updated_at")}
            data.update(host=old["host"], model=old["model"])
            self._write_model(data)
            return self.models.list_entries()

    def gate(self, project_root=None, *, host, model, effort="medium", account_ref=None):
        return self.gate_with_hosts(self.hosts(), host=host, model=model, effort=effort, account_ref=account_ref)

    def gate_with_hosts(self, hosts, *, host, model, effort="medium", account_ref=None):
        with self.pool_guard():
            workflow = self.workflow()
            entries = [e for e in self._entries() if e.get("host") == host and e.get("model") == model
                       and (account_ref is None or e.get("account_ref", "default") == account_ref)]
            card = next((e for e in entries if e.get("enabled")), entries[0] if entries else {})
            reason = self._gate_reason(card, workflow, self._installed(hosts, host, model))
            selection = dict(host=host, model=model, effort=effort, account_ref=account_ref)
            return dict(allow=not reason, reason=reason or "允许派发",
                        effective_selection={"requested": selection, "applied": selection if not reason else None})

    @staticmethod
    def _gate_reason(card, workflow, installed):
        from offline_model import is_offline
        free = _is_explicitly_free(card)
        reason = ""
        if not workflow["enabled"]:
            reason = "项目工作流已关闭"
        elif not card:
            reason = "模型未在项目模型池中登记"
        elif workflow.get("v6_only_isolated") and not is_offline(card.get("host"), card.get("model")):
            reason = "此项目仅允许隔离模型任务，请选择本机 gguf/ 型号"
        elif not card.get("enabled"):
            reason = "模型已禁用"
        elif installed is None:
            reason = "正在检测宿主"
        elif not installed:
            reason = "宿主未安装"
        elif card.get("quota_status") == "exhausted":
            reason = "已知模型额度耗尽，请刷新额度状态"
        elif not free and not workflow["paid_allowed"]:
            reason = "当前仅允许免费或本地模型"
        elif not free and workflow["enforce_model_call_limit"] and workflow["today_calls_actual"] >= workflow["max_model_calls"]:
            reason = "当日实测调用次数已达到上限"
        elif not free and workflow["enforce_paid_budget"]:
            reason = "尚无原生人民币费用观测，无法确认付费预算"
        return reason

    def display_pool(self):
        pending = False
        if self.hosts_override is not None:
            hosts = self.hosts()
        else:
            probe = self._host_probe(fresh=False)
            try:
                hosts = probe.result(timeout=.1)
            except FutureTimeout:
                if probe.done():
                    hosts = probe.result()
                else:
                    hosts = self._last_hosts
                    pending = True
        try:
            with self.pool_guard(wait=False):
                inputs = self._display_inputs()
        except PoolBusy:
            inputs = self.get_value("pool_view", dict(entries=[], settings=DEFAULT_WORKFLOW))
            pending = True
        return hosts, self._render_pool(inputs, hosts), pending

    def pool(self):
        hosts = self.hosts()
        with self.pool_guard():
            inputs = self._pool_inputs()
        return self._render_pool(inputs, hosts)

    def _render_pool(self, inputs, hosts):
        workflow = dict(inputs["settings"], **self.today_usage())
        entries = [dict(e) for e in inputs["entries"]]
        for e in entries:
            e.setdefault("account_ref", "default")
            e.setdefault("priority", 10)
            for k, v in (("quota_status", "unknown"), ("quota_source", "manual"), ("quota_updated_at", "")):
                e.setdefault(k, v)
            e["efforts"] = EFFORTS.get(e["host"], ["default"])
            e["host_installed"] = self._installed(hosts, e["host"], e["model"])
            reason = self._gate_reason(e, workflow, e["host_installed"])
            e.update(dispatch_allowed=not reason, reason=reason or "允许派发")
        return {"entries": sorted(entries, key=lambda e: (-e["priority"], e["id"])), "workflow": workflow}

    def create_run(self, data):
        return self.create_once(data)[0]

    def create_once(self, data):
        """Atomically claim an optional client submission id before starting a runner."""
        submission = data.get("submission_id")
        if submission is not None:
            if not isinstance(submission, str) or not re.fullmatch(r"[a-fA-F0-9-]{32,36}", submission):
                raise ValueError("提交标识无效")
            fingerprint = digest(data)
        from task_policy import policy, artifact
        limits = policy(data.get("execution_policy", {}))
        specs = data.get("stages")
        if not isinstance(specs, list) or not 1 <= len(specs) <= 256:
            raise ValueError("流水线须包含 1–256 个阶段")
        stages = []
        for seq, spec in enumerate(specs, 1):
            sid = spec.get("stage_id") or f"s{seq}"
            if not isinstance(sid, str) or not re.fullmatch(r"[\w-]{1,64}", sid):
                raise ValueError("阶段 ID 不合法")
            for key in ("host", "model", "prompt"):
                if not isinstance(spec.get(key), str) or not spec[key].strip():
                    raise ValueError(f"阶段缺少 {key}")
            dep = spec.get("depends_on")
            if dep is not None and not isinstance(dep, (str, list)):
                raise ValueError("depends_on 必须为阶段 ID 或 ID 数组")
            if any(not isinstance(i, str) for i in dependencies(spec)):
                raise ValueError("依赖阶段 ID 必须为字符串")
            for field in ("expected_artifacts", "context_block_ids"):
                if not isinstance(spec.get(field, []), list):
                    raise ValueError(f"{field} 必须为数组")
            for p in spec.get("expected_artifacts", []):
                artifact(self.project, p)
            for bid in spec.get("context_block_ids", []):
                self.archive.expand(bid)
            config = dict(host=spec["host"], model=spec["model"], effort=spec.get("effort") or "medium")
            stages.append(dict(stage_id=sid, seq=seq, title=spec.get("title") or f"阶段 {seq}",
                               depends_on=dep, **config, prompt=spec["prompt"],
                               expected_artifacts=spec.get("expected_artifacts", []),
                               context_block_ids=spec.get("context_block_ids", []),
                               state="waiting" if dep else "ready", call_id="", duration_ms=None,
                               output="", stderr="", error="", requested_config=config, applied_config=None,
                               failover_attempts=[], usage=dict(input_tokens=None, output_tokens=None,
                               reasoning_tokens=None, quality="unknown"), handoff_sha256="",
                                changed_files=[], review=None, attempt=1, attempt_history=[], recovery_log=[]))
        from offline_model import is_offline
        offline = [is_offline(s["host"], s["model"]) for s in stages]
        if any(offline) or limits.get("process_isolation"):
            if not all(offline) or any(s["expected_artifacts"] for s in stages):
                raise ValueError("进程隔离仅支持本机 gguf/ 型号与文本结果，不能混用其他执行端或要求文件产物")
            if data.get("isolate_worktree"):
                raise ValueError("隔离模型只接收文本，请关闭分支工作区")
            limits.update(process_isolation=True, explicit_inputs=True, read_only=True)
        self.require_task_boundary(limits)
        ids = {s["stage_id"] for s in stages}
        if len(ids) != len(stages):
            raise ValueError("阶段 ID 重复")
        resolved = set()
        while len(resolved) < len(ids):
            available = {s["stage_id"] for s in stages if set(dependencies(s)) <= resolved}
            if not available - resolved:
                raise ValueError("流水线存在循环或未知依赖")
            resolved |= available
        stamp = now()
        run = dict(run_id="run-" + uuid.uuid4().hex[:20], kind="single" if len(stages) == 1 else "pipeline",
                   title=data.get("title") or stages[0]["title"], state="queued",
                   created_at=stamp, updated_at=stamp, isolate_worktree=not limits.get("process_isolation") and bool(data.get("isolate_worktree", True)),
                   allow_failover=not limits.get("explicit_inputs") and bool(data.get("allow_failover", True)), auto_start=bool(data.get("auto_start", True)),
                   worktree_branch="", worktree_path="", execution_policy=limits, stages=stages)
        with self.connect(write=True) as db:
            if submission is not None:
                key = "submission:" + submission
                prior = db.execute("SELECT data FROM v6_kv WHERE key=?", (key,)).fetchone()
                if prior:
                    receipt = json.loads(prior[0])
                    if receipt["hash"] != fingerprint:
                        raise ValueError("提交内容已变化，请重新核对任务")
                    return self._load_run(db, receipt["run_id"]), False
                db.execute("INSERT INTO v6_kv VALUES (?,?)",
                           (key, dumps(dict(run_id=run["run_id"], hash=fingerprint))))
            self._save_run(db, run)
        return run, True

    @staticmethod
    def _save_run(db, run):
        body = {k: v for k, v in run.items() if k != "stages"}
        db.execute("INSERT INTO v6_runs VALUES (?,?,?) ON CONFLICT(run_id) DO UPDATE SET state=excluded.state,data=excluded.data",
                   (run["run_id"], run["state"], dumps(body)))
        for stage in run["stages"]:
            steps = stage.get("tool_steps") or []
            if (stage["state"] == "accepted" and stage.get("acceptance_receipt") and
                    len(steps) >= 2 and not stage.get("recovery_log")):
                from task_policy import TOOL_LABELS
                if len(steps) <= 8 and all(isinstance(x, str) and x in TOOL_LABELS.values() for x in steps):
                    db.execute("INSERT OR IGNORE INTO v6_examples VALUES (?,?,?,?)",
                               (run["run_id"], stage["stage_id"], "|".join(steps),
                                int(bool(stage["acceptance_receipt"].get("artifacts")))))
            db.execute("INSERT OR REPLACE INTO v6_stages VALUES (?,?,?,?,?)",
                       (run["run_id"], stage["stage_id"], stage["seq"], stage["state"],
                        dumps({k: v for k, v in stage.items() if k != "unresolved_turn_id"})))

    @staticmethod
    def _load_run(db, run_id):
        row = db.execute("SELECT data FROM v6_runs WHERE run_id=?", (run_id,)).fetchone()
        if not row:
            raise KeyError("任务不存在")
        run = json.loads(row[0])
        if run.get("run_id") != run_id:
            raise ValueError("任务记录与当前任务标识不符")
        run["stages"] = [json.loads(r[0]) for r in db.execute(
            "SELECT data FROM v6_stages WHERE run_id=? ORDER BY seq", (run_id,))]
        V6Store._pending_implementation(db, run)
        return run

    @staticmethod
    def _pending_implementation(db, run):
        for stage in run["stages"]:
            stage.pop("unresolved_turn_id", None)
            if stage["state"] not in ("pending_recovery", "failed", "cancelled", "rejected") and not (
                    run["state"] == "cancelled" and stage["state"] == "submitted"):
                continue
            row = db.execute("""SELECT id,status FROM task_dialogue_turns
                    WHERE task=? AND host='codex' AND role='implement' AND status!='not_sent'
                    ORDER BY seq DESC LIMIT 1""", (run["run_id"] + ":" + stage["stage_id"],)).fetchone()
            if row and row["status"] in ("pending", "unknown"):
                stage["unresolved_turn_id"] = row["id"]

    @contextmanager
    def _task_snapshot(self, *, timeout=30):
        # Task reads only need a committed SQLite snapshot, even while a
        # project writer holds the Python lock or waits for another process.
        check_db(self.path)
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=timeout)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            yield db

    def get_run(self, run_id):
        with self._task_snapshot() as db:
            return self._load_run(db, run_id)

    def run_summaries(self):
        """One snapshot for queue rows and the collaboration graph, without stage bodies."""
        with self._task_snapshot() as db:
            items = {}
            for row in db.execute("SELECT data FROM v6_runs ORDER BY rowid DESC"):
                body = json.loads(row[0])
                info = {k: body.get(k) for k in ("run_id", "title", "state", "kind", "updated_at",
                        "created_at", "worktree_branch", "isolate_worktree", "allow_failover", "execution_policy")}
                items[body["run_id"]] = dict(info, summary=True, stages=[])
            for row in db.execute("""
                SELECT run_id,stage_id,state,json_extract(data,'$.title','$.depends_on',
                    '$.host','$.model','$.effort','$.applied_config','$.requested_config') AS config
                FROM v6_stages ORDER BY run_id,seq"""):
                stage = dict(zip(("title", "depends_on", "host", "model", "effort",
                                  "applied_config", "requested_config"), json.loads(row["config"])))
                items[row["run_id"]]["stages"].append(dict(stage, stage_id=row["stage_id"], state=row["state"]))
            return list(items.values())

    def list_runs(self):
        with self._task_snapshot() as db:
            return [self._load_run(db, r[0]) for r in db.execute("SELECT run_id FROM v6_runs ORDER BY rowid DESC")]

    def cancelled_run_ids(self, run_ids):
        with self._task_snapshot() as db:
            return [row[0] for row in db.execute(
                "SELECT run_id FROM v6_runs WHERE run_id IN (SELECT value FROM json_each(?)) AND state='cancelled'",
                (dumps(list(run_ids)),))]

    def recovery_candidates(self):
        """Read recovery intents and active IDs from one snapshot, without stage outputs."""
        with self._task_snapshot() as db:
            active = {row[0] for row in db.execute(
                "SELECT DISTINCT run_id FROM v6_stages WHERE state IN ('running','reviewing')")}
            candidates = []
            for rid, data in db.execute("SELECT run_id,data FROM v6_runs ORDER BY rowid DESC"):
                body = json.loads(data)
                if body.get("run_id") != rid:
                    raise ValueError("任务记录与当前任务标识不符")
                pending = bool(body.get("pending_acceptance"))
                if pending or rid in active:
                    candidates.append((rid, pending))
            return candidates

    def active_run_ids(self, *, timeout=30):
        with self._task_snapshot(timeout=timeout) as db:
            return [row[0] for row in db.execute(
                "SELECT DISTINCT run_id FROM v6_stages WHERE state IN ('running','reviewing')")]

    def mark_interrupted(self, run_id):
        # The caller holds the per-run worker lock. Recheck the opening scan in this write transaction.
        with self.connect(write=True) as db:
            run = self._load_run(db, run_id)
            active = [s for s in run["stages"] if s["state"] in ("running", "reviewing")]
            if not active or run.get("pending_acceptance"):
                return
            for stage in active:
                stage.update(interrupted_from=stage["state"], state="pending_recovery",
                             error="上次进程中断，等待人工核对")
            run.update(state="pending_recovery", updated_at=now())
            self._save_run(db, run)

    def mutate_run(self, run_id, mutate, *, resolve_acceptance=False, reconcile_implementation=None):
        with self.connect(write=True) as db:
            run = self._load_run(db, run_id)
            if run.get("pending_acceptance") and not resolve_acceptance:
                raise ValueError("正在核对合并验收回执，请先重试验收")
            mutate(run)
            if reconcile_implementation:
                sid, turn_id = reconcile_implementation
                updated = db.execute("""UPDATE task_dialogue_turns SET status='reconciled'
                    WHERE id=? AND task=? AND host='codex' AND role='implement' AND status IN ('pending','unknown')""",
                    (turn_id, run_id + ":" + sid))
                if updated.rowcount != 1:
                    raise ValueError("轮次已变化，请刷新后核对。")
            run["updated_at"] = now()
            self._save_run(db, run)
            self._pending_implementation(db, run)
            return run

    def memory_view(self, query):
        with self.lock:
            view = query.get("view")
            if view == "context":
                with self.archive._connect() as db:
                    rows = db.execute("SELECT id,tier,substr(content,1,160),length(content),task_id,created_at "
                                      "FROM blocks ORDER BY created_at DESC")
                    return dict(context_blocks=[dict(id=r[0], tier=r[1], content=r[2], chars=r[3],
                                                     task_id=r[4], created_at=r[5]) for r in rows])
            result = self.memory.desktop_view(view, stage=query.get("stage", "active"), q=query.get("q", ""),
                                              offset=int(query.get("offset", 0)), entry_id=query.get("id", ""))
            if result.get("view") in ("canvas", "list"):
                result["settings"] = self.memory.get_settings()
            if result.get("view") == "canvas":
                result["canvas_layout"] = self.get_value("canvas", {"version": 1, "nodes": [], "edges": []})
            return result

    def memory_query(self, stage=None, q=""):
        with self.lock:
            words = str(q or "").casefold().split()

            def include(text):
                folded = text.casefold()
                return all(word in folded for word in words)

            rebuilt, entries = self.memory.indexed_entries(
                stage=stage, match=(lambda title, text: include(title + "\n" + text)) if words else None)
            with self.archive._connect() as db:
                blocks = [dict(id=r[0], tier=r[1], content=r[2], chars=len(r[2]), task_id=r[3], created_at=r[4])
                          for r in db.execute("SELECT id,tier,content,task_id,created_at FROM blocks ORDER BY created_at DESC")
                          if not words or include(r[2])]
            return dict(counts=rebuilt["counts"], settings=self.memory.get_settings(), entries=entries,
                        canvas_layout=self.get_value("canvas", {"version": 1, "nodes": [], "edges": []}),
                        context_blocks=blocks, context_status=self.archive.status())

    def memory_mutate(self, data, *, authenticated=False):
        if not authenticated:
            raise PermissionError("需要本地会话认证")
        action = data.get("action")
        with self.connect(write=True):
            if action == "update_settings":
                grant = self.memory.issue_grant("settings", ttl_seconds=60)
                self.memory.update_settings({k: data[k] for k in ("retention_days", "version_control") if k in data},
                                            grant_token=grant["token"])
            else:
                if action not in {"propose", "confirm", "pin", "unpin", "discard", "restore", "supersede"}:
                    raise ValueError("不支持的记忆操作")
                eid = data.get("entry_id")
                kind = data.get("kind", "fact")
                if eid:
                    kind = self.memory.indexed_kind(eid)
                    if kind is None:
                        raise ValueError("记忆条目不存在")
                grant = None
                if kind in ("agreement", "decision"):
                    grant = self.memory.issue_grant(eid or kind, ttl_seconds=60)["token"]
                payload = {k: data[k] for k in ("title", "text") if k in data}
                versions = None
                if action == "supersede":
                    replacement = data.get("replacement_id")
                    if not isinstance(replacement, str) or not isinstance(eid, str):
                        raise ValueError("请选择要替代的记忆")
                    payload = {"superseded_by": replacement}
                    versions = (data.get("entry_seq"),data.get("replacement_seq"))
                if grant and action not in ("confirm", "discard", "supersede"):
                    payload["_grant"] = self.memory.consume_grant(grant, eid or kind)
                    grant = None
                ev = self.memory.append_event("user", action, kind, payload, entry_id=eid,
                                              grant_token=grant, replacement_versions=versions)
                if action == "propose" and kind in ("fact", "lesson"):
                    self.memory.append_event("user", "confirm", kind, {}, entry_id=ev["entry_id"])
        if data.get("response") == "compact":
            return {"saved": True}
        return self.memory_query()

    def usage_calendar(self, year, month, metric="output_tokens", selected_date=""):
        if metric not in METRICS:
            raise ValueError("不支持的用量指标")
        days, groups, calls = {}, {}, []
        for d in range(1, calendar.monthrange(year, month)[1] + 1):
            dt = datetime(year, month, d, tzinfo=ZONE)
            key = dt.date().isoformat()
            days[key] = dict(date=key, state="none", actual_total=None, has_unknown=False,
                             has_estimated=False, intensity=0, badge="", is_weekend=dt.weekday() >= 5,
                             is_today=key == datetime.now(ZONE).date().isoformat(), shares=[], hours=[])
        for call in self.ledger.export()["calls"]:
            stamp = datetime.fromisoformat(call["recorded_at"].replace("Z", "+00:00")).astimezone(ZONE)
            day = days.get(stamp.date().isoformat())
            if day is None:
                continue
            meta, result = call["metadata"], call.get("result") or {}
            if undispatched(result):
                continue
            host, model = meta["agent"], meta["model"]
            key = f"{host}::{model}"
            color = "#" + digest(key)[:6]
            groups[key] = dict(key=key, host=host, agent=host, model=model, color=color)
            obs = [o for o in result.get("observations", []) if o["metric"] == metric]
            if not obs:
                obs = [dict(value=None, quality="unknown")]
            for o in obs:
                value, quality = o["value"], o["quality"]
                day["hours"].append(dict(hour=stamp.hour, key=key, model=model, agent=host, value=value, quality=quality))
                day["has_unknown"] |= quality == "unknown"
                day["has_estimated"] |= quality == "estimated"
                if quality == "actual" and value is not None:
                    day["actual_total"] = (day["actual_total"] or 0) + value
            if not selected_date or selected_date == day["date"]:
                route = {k: result[k] for k in ("logical_call_id", "requested_config", "applied_config", "failover_attempts") if k in result}
                calls.append(dict(id=call["id"], recorded_at=call["recorded_at"], agent=host, model=model,
                                  task_id=meta["task_id"], outcome=result.get("outcome", "running"),
                                  duration_ms=result.get("duration_ms"), observations=result.get("observations", []),
                                  review=call["review"], route=route or None))
        maximum = max((d["actual_total"] or 0 for d in days.values()), default=0)
        for day in days.values():
            total = day["actual_total"]
            day["state"] = ("actual" if total else "zero") if total is not None else (
                "unknown" if day["has_unknown"] else "estimated" if day["has_estimated"] else "none")
            day["intensity"] = (total or 0) / maximum if maximum else 0
            day["badge"] = "?" if day["has_unknown"] else "~" if day["has_estimated"] else ""
            values = {}
            for h in day["hours"]:
                if h["quality"] == "actual":
                    values[h["key"]] = values.get(h["key"], 0) + h["value"]
            day["shares"] = [dict(key=k, color=groups[k]["color"], fraction=v / total if total else 0, value=v)
                             for k, v in values.items()]
        return dict(year=year, month=month, metric=metric, available_metrics=METRICS,
                    total_records=len(calls), groups=list(groups.values()), days=list(days.values()), calls=calls)
