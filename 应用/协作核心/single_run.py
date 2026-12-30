"""One-shot execution loop bound to a fixed project.

The public entry points keep the deterministic dispatch gate in front of every
process start, link an Exchange task to one logical call and one concrete
CallLedger attempt, and never promote a finished run to independent acceptance.
Native token counters are recorded exactly as observed: a measured ``0`` stays
``0`` and an unavailable counter stays ``None`` / ``unknown``.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import threading
import time
from pathlib import Path
import uuid

from call_ledger import CallLedger
from dispatch_policy import evaluate_dispatch
from model_cards import ModelCardsStore
from project_connector import Exchange
import pool_router
import stage_executors

__all__ = [
    "SingleRunCancelled",
    "SingleRunSession",
    "default_runner",
    "run_single",
]

_USAGE_METRICS = (
    "input_tokens",
    "output_tokens",
    "reasoning_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
)
_OBSERVATION_SCHEMA = {"id", "metric", "value", "quality", "source"}
_HOST_SOURCES = {
    "gemini": "gemini-cli-json",
    "codex": "codex-cli-exec",
    "opencode": "opencode-step-finish",
    "workbuddy": "workbuddy-native",
}


class SingleRunCancelled(RuntimeError):
    """Raised by a runner when the operator cancelled the single run."""


def _sha256(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _clean_observation(item) -> dict | None:
    if not isinstance(item, dict) or set(item) != _OBSERVATION_SCHEMA:
        return None
    metric = item.get("metric")
    quality = item.get("quality")
    value = item.get("value")
    source = item.get("source")
    identifier = item.get("id")
    if (not isinstance(identifier, str) or not identifier.strip()
            or not isinstance(source, str) or not source.strip()
            or metric not in _USAGE_METRICS
            or quality not in {"actual", "estimated", "unknown"}):
        return None
    if quality == "unknown":
        if value is not None:
            return None
    elif type(value) is not int or value < 0:
        return None
    return dict(id=identifier, metric=metric, value=value, quality=quality,
                source=source)


def _observations(call_id: str, host: str, result: dict | None) -> list[dict]:
    """Merge runner observations and usage without inventing measured zeros."""
    result = result if isinstance(result, dict) else {}
    observations: list[dict] = []
    seen_metrics: set[str] = set()
    seen_keys: set[tuple[str, str, str]] = set()

    def add(item: dict) -> None:
        key = (item["source"], item["id"], item["metric"])
        if key in seen_keys:
            return
        seen_keys.add(key)
        observations.append(item)
        seen_metrics.add(item["metric"])

    raw = result.get("observations")
    if isinstance(raw, list):
        for candidate in raw:
            cleaned = _clean_observation(candidate)
            if cleaned is not None:
                add(cleaned)

    usage = result.get("usage")
    source = str(result.get("usage_source") or _HOST_SOURCES.get(host, f"{host}-single-run"))
    if isinstance(usage, dict):
        for metric in _USAGE_METRICS:
            if metric in seen_metrics or metric not in usage:
                continue
            value = usage[metric]
            if value is None:
                add(dict(id=f"{call_id}:{metric}", metric=metric, value=None,
                         quality="unknown", source=source))
            elif type(value) is int and value >= 0:
                add(dict(id=f"{call_id}:{metric}", metric=metric, value=value,
                         quality="actual", source=source))

    for metric in ("input_tokens", "output_tokens"):
        if metric not in seen_metrics:
            add(dict(id=f"{call_id}:{metric}", metric=metric, value=None,
                     quality="unknown", source=source))
    return observations


def _route_totals(call_id, measurements):
    """A logical total is known only if every executed candidate supplied the metric."""
    totals = []
    for metric in _USAGE_METRICS:
        groups = [[o for o in items if o["metric"] == metric] for items in measurements]
        if not any(groups):
            continue
        rows = [o for group in groups for o in group]
        if not all(groups) or any(o["quality"] == "unknown" for o in rows):
            value, quality = None, "unknown"
        else:
            value = sum(o["value"] for o in rows)
            quality = "estimated" if any(o["quality"] == "estimated" for o in rows) else "actual"
        totals.append(dict(id=f"{call_id}:{metric}", source="single-run-failover",
                           metric=metric, value=value, quality=quality))
    return totals


def default_runner(project_root, stage, handoff=None, *, ledger, call_id,
                   task_id, attempt, timeout=180, cancel_event=None):
    """Dispatch one single run to the existing executor implementation."""
    host = str(stage.get("executor") or "").casefold()
    common = dict(
        ledger=ledger,
        call_id=call_id,
        task_id=task_id,
        attempt=attempt,
        timeout=timeout,
        cancel_event=cancel_event,
    )
    if host == "codex":
        return stage_executors.run_codex_stage(project_root, stage, handoff, **common)
    if host == "opencode":
        return stage_executors.run_opencode_stage(project_root, stage, handoff, **common)
    if host == "gemini":
        return stage_executors.run_gemini_stage(project_root, stage, handoff, **common)
    if host == "workbuddy":
        try:
            config = ModelCardsStore(project_root).get_workbuddy_config()
        except Exception:
            config = {}
        return stage_executors.run_workbuddy_stage(
            project_root,
            stage,
            handoff,
            wb_home=config.get("home") or stage_executors.DEFAULT_WB_HOME,
            wb_profile=config.get("profile") or stage_executors.DEFAULT_WB_PROFILE,
            **common,
        )
    raise ValueError(f"unsupported single-run host: {host}")


class SingleRunSession:
    """A prepared single run. ``run`` is safe to call from a worker thread."""

    def __init__(self, project_root, *, host: str, model: str, prompt: str,
                 effort: str = "medium", title: str | None = None,
                 files: list[str] | None = None,
                 acceptance: list[str] | None = None,
                 task_id: str | None = None,
                 logical_call_id: str | None = None,
                 call_id: str | None = None, attempt: int = 1,
                 account_ref: str | None = None, timeout: int = 180,
                 phase: str = "implement", runner=None,
                 allow_failover: bool = False, max_attempts: int = 3, local_plan=None):
        self.project_root = Path(project_root).resolve(strict=True)
        self.host = str(host or "").strip().casefold()
        self.model = str(model or "").strip()
        self.effort = str(effort or "medium").strip()
        if self.host == "gemini" and self.effort != "default":
            raise ValueError("Gemini CLI 单次运行仅支持 default 思考档次")
        self.prompt = str(prompt or "")
        if not self.prompt.strip():
            raise ValueError("single-run prompt must be non-empty")
        self.title = title
        self.files = list(files) if files else None
        self.acceptance = list(acceptance) if acceptance else None
        self.task_id = str(task_id) if task_id else None
        self.logical_call_id = str(logical_call_id or uuid.uuid4().hex)
        self.call_id = str(call_id) if call_id else None
        if type(attempt) is not int or attempt < 1:
            raise ValueError("attempt must be a positive integer")
        self.attempt = attempt
        self.account_ref = account_ref
        self.timeout = timeout
        self.phase = phase
        self.local_plan = local_plan
        self.runner = runner or default_runner
        self.allow_failover = bool(allow_failover)
        if type(max_attempts) is not int or max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        self.max_attempts = max_attempts
        self._cancel = threading.Event()
        self._cancel_reason = "用户取消"
        self._lock = threading.Lock()
        self._running = False
        self._result: dict | None = None

    def cancel(self, reason: str = "用户取消") -> None:
        """Request cancellation; a runner observes ``cancel_event`` when it can."""
        self._cancel_reason = str(reason or "用户取消")
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self) -> dict:
        with self._lock:
            if self._result is not None:
                return dict(self._result)
            if self._running:
                raise RuntimeError("single run is already executing")
            self._running = True
        try:
            result = self._run_once()
        finally:
            with self._lock:
                self._running = False
        with self._lock:
            if self._result is None:
                self._result = result
            return dict(self._result)

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _base_result(self, **values) -> dict:
        data = {
            "allowed": False,
            "started": False,
            "duplicate": False,
            "ok": False,
            "reason": "",
            "error": "",
            "output": "",
            "project_root": str(self.project_root),
            "host": self.host,
            "model": self.model,
            "effort": self.effort,
            "task_id": self.task_id,
            "logical_call_id": self.logical_call_id,
            "call_id": self.call_id,
            "attempt": self.attempt,
            "outcome": None,
            "task_state": None,
            "submitted": False,
            "accepted": False,
            "cancelled": False,
            "requested_config": None,
            "applied_config": None,
            "failover_attempts": [],
            "usage": {},
            "observations": [],
            "ledger_result": None,
            "duration_ms": None,
        }
        data.update(values)
        return data

    def _finish_ledger(self, ledger: CallLedger, call_id: str, outcome: str,
                       duration_ms: int, observations: list[dict],
                       route: dict | None = None, charges=None) -> dict | None:
        record = ledger.get(call_id)
        if record.get("result") is not None:
            return record["result"]
        ledger.finish(call_id, outcome, duration_ms, observations, route=route, charges=charges)
        return ledger.get(call_id)["result"]

    def _task_for(self, exchange: Exchange) -> dict:
        if self.task_id:
            return exchange.get(self.task_id)
        if self.files:
            files = self.files
        else:
            note = (exchange.project / ".workbench" / "single-run"
                    / f"{self.logical_call_id}.md")
            note.parent.mkdir(parents=True, exist_ok=True)
            if not note.exists():
                note.write_text(
                    "# Single run boundary\n\n"
                    "This file records the single-run task boundary; the prompt "
                    "lives in the Exchange task body.\n",
                    encoding="utf-8",
                )
            files = [note.relative_to(exchange.project).as_posix()]
        acceptance = self.acceptance or ["执行结果需人工复审，不自动验收"]
        title = (self.title or self.prompt.strip().splitlines()[0][:80]
                 or "单次指令")
        return exchange.enqueue(title[:160], self.prompt, files, acceptance)

    def _run_once(self) -> dict:
        decision = evaluate_dispatch(
            self.project_root,
            host=self.host,
            model=self.model,
            effort=self.effort,
            account_ref=self.account_ref,
        )
        requested = decision.get("effective_selection", {}).get("requested")
        if not decision.get("allow"):
            return self._base_result(
                allowed=False,
                reason=str(decision.get("reason") or "派发门禁拒绝"),
                requested_config=requested,
            )

        call_id = self.call_id or uuid.uuid4().hex
        self.call_id = call_id

        # Refuse a re-used call identity before touching the task or any process.
        ledger = CallLedger(self.project_root)
        try:
            existing = ledger.get(call_id)
        except ValueError:
            existing = None
        if existing is not None:
            metadata = existing.get("metadata") or {}
            terminal = existing.get("result") or {}
            outcome = terminal.get("outcome")
            attempts = terminal.get("failover_attempts") or []
            measured = [a["observations"] for a in attempts if "observations" in a]
            usage = {o["metric"]: o["value"] for o in _route_totals(call_id, measured)}
            task_state = self._task_state(ledger.exchange, metadata.get("task_id"))
            return self._base_result(
                allowed=True,
                duplicate=True,
                started=False,
                ok=outcome == "completed" and task_state in ("review", "accepted", "blocked"),
                task_state=task_state,
                reason="call_id 已存在，拒绝重复启动或重复计费",
                task_id=metadata.get("task_id"),
                outcome=outcome,
                ledger_result=terminal or None,
                applied_config=terminal.get("applied_config"),
                failover_attempts=attempts,
                usage=usage,
                observations=list(terminal.get("observations") or []),
                requested_config=requested,
            )

        try:
            exchange = Exchange(self.project_root)
            task = self._task_for(exchange)
        except Exception as exc:
            return self._base_result(
                allowed=True,
                reason=f"任务关联失败：{type(exc).__name__}: {exc}",
                requested_config=requested,
            )

        metadata = {
            "task_id": task["id"],
            "phase": self.phase,
            "attempt": self.attempt,
            "agent": self.host,
            "model": self.model,
            "usage_profile": f"{self.host}-single-run-v1",
            "prompt_digest": hashlib.sha256(self.prompt.encode("utf-8")).hexdigest(),
            "configuration_digest": _sha256({
                "host": self.host,
                "model": self.model,
                "effort": self.effort,
                "account_ref": self.account_ref,
            }),
            "task_kind": "single_run",
            "executor": self.host,
            "version": "single-run-v1",
            "record_origin": "single_run",
            # CallLedger has no separate logical-call column; this optional
            # free-form identifier groups retries of the same logical call.
            "experiment_id": self.logical_call_id,
        }
        if self.account_ref:
            metadata["account_alias"] = str(self.account_ref)
        try:
            ledger.begin(call_id, metadata)
        except ValueError as exc:
            return self._base_result(
                allowed=True,
                reason=f"call_id 关联冲突：{exc}",
                task_id=task["id"],
                requested_config=requested,
            )

        claim = None
        started_at = time.monotonic()
        try:
            claimed = exchange.claim(task["id"], worker=f"single:{self.host}")
            claim = claimed["claim"]
        except Exception as exc:
            duration_ms = max(0, round((time.monotonic() - started_at) * 1000))
            observations = _observations(call_id, self.host, {})
            ledger_result = self._finish_ledger(
                ledger, call_id, "failed", duration_ms, observations)
            return self._base_result(
                allowed=True,
                started=False,
                task_id=task["id"],
                call_id=call_id,
                outcome="failed",
                task_state=self._task_state(exchange, task["id"]),
                reason=f"任务领取失败：{type(exc).__name__}: {exc}",
                error=str(exc),
                duration_ms=duration_ms,
                observations=observations,
                ledger_result=ledger_result,
                requested_config=requested,
            )

        if self._cancel.is_set():
            duration_ms = max(0, round((time.monotonic() - started_at) * 1000))
            observations = _observations(call_id, self.host, {})
            ledger_result = self._finish_ledger(
                ledger, call_id, "interrupted", duration_ms, observations)
            task_state = self._recover(exchange, task["id"], claim, "cancel",
                                       self._cancel_reason)
            return self._base_result(
                allowed=True,
                started=False,
                task_id=task["id"],
                call_id=call_id,
                outcome="interrupted",
                task_state=task_state,
                cancelled=True,
                reason=self._cancel_reason,
                duration_ms=duration_ms,
                observations=observations,
                ledger_result=ledger_result,
                requested_config=requested,
            )

        stage = {
            "goal_id": task["id"],
            "stage_id": self.logical_call_id,
            "executor": self.host,
            "model": self.model,
            "effort": self.effort,
            "prompt": self.prompt,
        }
        runner_result: dict = {}
        failure: BaseException | None = None
        from benefits.costs import charges
        routing: dict | None = None
        plan = None
        local_uncertain = False
        try:
            from dispatch_control import Control
            from model_pool import ModelPoolStore
            control = Control(self.project_root, task["id"], "single",
                              ModelPoolStore(self.project_root), pinned=not self.allow_failover)
            if self.local_plan is not None:
                from local_plan import prepare
                local_uncertain = True
                plan = prepare(self, task, claim, stage)
                local_uncertain = bool(plan and plan["plan"] == "split")
            if self.allow_failover:
                routing = self._route(stage, ledger, call_id, task, control)
                runner_result = routing.get("runner_result") or {}
            else:
                invoke = control.wrap(lambda _: self._call_runner(stage, ledger, call_id, task))
                runner_result = invoke(dict(host=self.host, model=self.model, effort=self.effort))
            if not isinstance(runner_result, dict):
                raise ValueError("runner must return a dictionary")
        except BaseException as exc:  # keep the ledger terminal even on cancellation
            failure = exc

        duration_ms = (max(0, round((time.monotonic() - started_at) * 1000))
                       if routing is not None
                       else self._duration(started_at, runner_result))
        cancelled = (
            self._cancel.is_set()
            or bool(runner_result.get("cancelled"))
            or bool(runner_result.get("interrupted"))
            or isinstance(failure, (SingleRunCancelled,
                                    stage_executors.StageInterrupted))
        )
        if cancelled:
            outcome = "interrupted"
        elif failure is not None or not runner_result.get("ok"):
            outcome = "failed"
        else:
            outcome = "completed"

        output = str(runner_result.get("output") or "")
        needs_manual_recovery = bool((local_uncertain and (failure is not None or not runner_result.get('ok'))) or (routing and routing.get("needs_manual_recovery"))
                                     or runner_result.get("dispatch_blocked")
                                     or (runner_result and not runner_result.get("ok")
                                         and pool_router.classify_failure(runner_result)[0] == pool_router.TIMEOUT_OR_UNKNOWN))
        if failure is not None:
            error = f"{type(failure).__name__}: {failure}"
            reason = self._cancel_reason if cancelled else error
        else:
            error = str(runner_result.get("error") or "")
            reason = self._cancel_reason if cancelled else error
        if needs_manual_recovery and not cancelled:
            reason = str((routing or {}).get("reason") or error or
                         "结果未知，等待人工确认后再决定是否重试")
        if routing is not None:
            requested = routing.get("requested_config") or requested
            applied = routing.get("applied_config")
            failover_attempts = list(routing.get("failover_attempts") or [])
            route_outcome = routing.get("outcome")
        else:
            applied = runner_result.get("applied_config")
            failover_attempts = []
            route_outcome = None
        if not isinstance(applied, dict):
            applied = None

        measurements = [a["observations"] for a in failover_attempts if "observations" in a]
        usage = runner_result.get("usage")
        observations = _observations(call_id, self.host, runner_result)
        if len(measurements) > 1:
            observations = _route_totals(call_id, measurements)
            usage = {o["metric"]: o["value"] for o in observations}
        elif measurements:
            observations = measurements[0]
            if not isinstance(usage, dict):
                usage = {o["metric"]: o["value"] for o in _route_totals(call_id, measurements)}
        ledger_result = self._finish_ledger(
            ledger,
            call_id,
            outcome,
            duration_ms,
            observations,
            charges=charges(runner_result) if len(measurements) <= 1 else None,
            route={
                "plan_receipt": plan,
                "logical_call_id": self.logical_call_id,
                "requested_config": requested,
                "applied_config": applied,
                "failover_attempts": failover_attempts,
            },
        )

        task_state = None
        task_error = ""
        if outcome == "completed":
            try:
                exchange.submit(task["id"], claim,
                                output or "单次执行完成，待人工复审")
                task_state = "review"
            except Exception as exc:
                task_error = f"{type(exc).__name__}: {exc}"
                task_state = self._recover(
                    exchange, task["id"], claim, "cancel", f"提交失败：{task_error}")
        else:
            # An unknown outcome must not be requeued: another worker could
            # replay a call that already did work. Cancel and require a human.
            action = "cancel" if (outcome == "interrupted" or needs_manual_recovery) else "requeue"
            task_state = self._recover(exchange, task["id"], claim, action, reason)
            if outcome == "failed" and task_state not in {"queued", "cancelled"}:
                task_state = self._recover(
                    exchange, task["id"], claim, "cancel", reason)

        return self._base_result(
            allowed=True,
            started=True,
            ok=outcome == "completed" and task_state == "review" and not task_error,
            reason=task_error or reason,
            error=task_error or error,
            output=output,
            task_id=task["id"],
            call_id=call_id,
            outcome=outcome,
            plan_receipt=plan,
            route_outcome=route_outcome,
            task_state=task_state,
            submitted=task_state == "review",
            accepted=False,
            cancelled=outcome == "interrupted",
            requested_config=requested,
            applied_config=applied,
            failover_attempts=failover_attempts,
            usage=usage if isinstance(usage, dict) else {},
            observations=observations,
            ledger_result=ledger_result,
            duration_ms=duration_ms,
        )

    def _route(self, stage: dict, ledger: CallLedger, call_id: str,
               task: dict, control) -> dict:
        """Run the same logical call through authorized pool candidates."""

        measured = {}

        def candidate_key(selection):
            return selection["host"], selection["model"], selection["account_ref"]

        def execute(selection: dict) -> dict:
            if self._cancel.is_set():
                return {"ok": False, "cancelled": True, "output": "",
                        "error": self._cancel_reason}
            attempt_stage = dict(stage, executor=selection["host"], model=selection["model"],
                                 effort=selection["effort"])
            candidate_id = uuid.uuid4().hex if measured else call_id
            from benefits.costs import pinned, charges
            from pricing_catalog import accounting
            version = pinned(self.project_root, selection["host"], selection["model"])
            result = None
            try:
                result = self._call_runner(attempt_stage, ledger, candidate_id, task)
                return result
            finally:
                obs = _observations(candidate_id, selection["host"], result)
                part = dict(call_id=candidate_id, observations=obs)
                if version or charges(result):
                    if version:
                        from pricing_catalog import METERS
                        part["price_version"] = dict(
                            terms={k: v for k, v in version.items() if k not in METERS},
                            rates=[dict(metric=m, rate=version[m]) for m in METERS])
                    part["accounting"] = accounting(dict(price_version=version, usage_profile="single"),
                                                    dict(observations=obs, charges=charges(result) or {}))
                measured[candidate_key(selection)] = part

        route = pool_router.route_with_failover(
            self.project_root,
            host=self.host,
            model=self.model,
            effort=self.effort,
            account_ref=self.account_ref,
            allow_failover=True,
            max_attempts=self.max_attempts,
            logical_call_id=self.logical_call_id,
            execute=control.wrap(execute),
        )
        for attempt in route["failover_attempts"]:
            measurement = measured.get(candidate_key(attempt))
            if measurement is not None:
                attempt.update(measurement)
        return route

    def _call_runner(self, stage: dict, ledger: CallLedger, call_id: str,
                     task: dict) -> dict:
        kwargs = {
            "ledger": ledger,
            "call_id": call_id,
            "task_id": task["id"],
            "attempt": self.attempt,
            "timeout": self.timeout,
            "cancel_event": self._cancel,
        }
        try:
            parameters = list(inspect.signature(self.runner).parameters.values())
        except (TypeError, ValueError):
            parameters = []
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters):
            accepted = kwargs
        else:
            names = {p.name for p in parameters
                     if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                   inspect.Parameter.KEYWORD_ONLY)}
            accepted = {key: value for key, value in kwargs.items() if key in names}
        return self.runner(self.project_root, stage, None, **accepted)

    @staticmethod
    def _duration(started_at: float, result: dict) -> int:
        value = result.get("duration_ms") if isinstance(result, dict) else None
        if type(value) in (int, float) and value >= 0:
            return int(round(value))
        return max(0, round((time.monotonic() - started_at) * 1000))

    @staticmethod
    def _task_state(exchange: Exchange, task_id: str) -> str | None:
        try:
            return exchange.get(task_id)["state"]
        except Exception:
            return None

    @staticmethod
    def _recover(exchange: Exchange, task_id: str, claim: str, action: str,
                 reason: str) -> str | None:
        try:
            exchange.recover(task_id, str(reason)[:1000], action=action,
                             expected_claim=claim)
        except Exception:
            if action == "requeue":
                try:
                    exchange.recover(task_id, str(reason)[:1000], action="cancel",
                                     expected_claim=claim)
                except Exception:
                    pass
        return SingleRunSession._task_state(exchange, task_id)


def run_single(project_root, **kwargs) -> dict:
    """Convenience wrapper around :class:`SingleRunSession`."""
    runner = kwargs.pop("runner", None)
    return SingleRunSession(project_root, runner=runner, **kwargs).run()
