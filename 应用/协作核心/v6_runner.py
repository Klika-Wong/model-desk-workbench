"""Streaming V6 execution, explicit acceptance, isolated evidence and real terminals."""
from __future__ import annotations

import asyncio
import base64
from collections import deque
from contextlib import ExitStack, contextmanager
import difflib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid

import httpx
from pool_router import route_with_failover
import stage_executors
from task_process import TaskProcess
from artifact_acceptance import inspect_artifacts
import worktree_runner
from workspace_tree import resolve_effective_rules
from v6_store import V6Store, dependencies, digest, dumps, now, safe_relative

FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TOKEN_FIELDS = ("input_tokens", "output_tokens", "reasoning_tokens", "cache_read_tokens", "cache_write_tokens")


class EventBus:
    """Each client owns its queue; publishing never consumes another client's event."""
    def __init__(self, history_size=512):
        self.lock = threading.RLock()
        self.clients = set()
        self._notifiers = {}
        self.history = deque(maxlen=max(1, history_size))
        self.serial = 0
        self.state_serial = 0
        self.closed = threading.Event()

    def _wake(self, target):
        entry = self._notifiers.get(target)
        if not entry:
            return
        loop, wake = entry
        try:
            loop.call_soon_threadsafe(wake.set)
        except RuntimeError:
            pass

    def close(self):
        self.closed.set()
        with self.lock:
            for target in tuple(self._notifiers):
                self._wake(target)

    def publish(self, event, data):
        with self.lock:
            self.serial += 1
            if event in ("run_updated", "terminal_started", "terminal_exit"):
                self.state_serial = self.serial
            message = {"event": event, "data": data, "id": str(self.serial)}
            self.history.append(message)
            for target in tuple(self.clients):
                try:
                    target.put_nowait(message)
                except queue.Full:
                    self._reset(target)
                self._wake(target)
            return message

    @staticmethod
    def _drain(target):
        while True:
            try:
                target.get_nowait()
            except queue.Empty:
                break

    def _reset(self, target):
        self._drain(target)
        target.put_nowait({"event": "stream_reset", "data": {}, "id": str(self.serial)})

    def _recover(self, target, snapshot):
        with self.lock:
            version = self.state_serial
        data = snapshot()
        with self.lock:
            if version != self.state_serial:
                # A durable update crossed the read. Retry without blocking publishers.
                self._reset(target)
                return None
            self._drain(target)
            return {"event": "stream_reset", "data": data, "id": str(self.serial)}

    def subscribe(self, last_id=None):
        target = queue.Queue(maxsize=self.history.maxlen)
        with self.lock:
            oldest = int(self.history[0]["id"]) if self.history else self.serial + 1
            if last_id and not oldest - 1 <= int(last_id) <= self.serial:
                self._reset(target)
            elif last_id:
                for event in self.history:
                    if int(event["id"]) > int(last_id):
                        target.put_nowait(event)
            self.clients.add(target)
        return target

    def unsubscribe(self, target):
        with self.lock:
            self.clients.discard(target)
            self._notifiers.pop(target, None)

    async def events(self, request, snapshot):
        target = self.subscribe(request.headers.get("last-event-id"))
        loop = asyncio.get_running_loop()
        wake = asyncio.Event()
        with self.lock:
            self._notifiers[target] = (loop, wake)
            if not target.empty() or self.closed.is_set():
                wake.set()
        try:
            yield {"event": "ping", "data": dumps({"ts": now()})}
            while not self.closed.is_set() and not await request.is_disconnected():
                try:
                    item = target.get_nowait()
                    if item["event"] == "stream_reset":
                        item = await asyncio.to_thread(self._recover, target, snapshot)
                        if item is None:
                            continue
                    yield dict(item, data=dumps(item["data"]))
                except queue.Empty:
                    wake.clear()
                    if not target.empty() or self.closed.is_set():
                        continue
                    try:
                        await asyncio.wait_for(wake.wait(), timeout=1.0)
                    except asyncio.TimeoutError:
                        pass
        finally:
            self.unsubscribe(target)


def kill_process_tree(proc):
    if os.name == "nt" and isinstance(proc, TaskProcess):
        proc.stop_windows_tree()
        return
    if proc is None or proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            result = subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                    capture_output=True, timeout=10, creationflags=FLAGS)
            failed = result.returncode != 0
        except (OSError, subprocess.TimeoutExpired):
            failed = True
        if failed and proc.poll() is None:
            proc.kill()
    else:
        import signal
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3)


def _spawn(command, cwd, env=None):
    if env is None:
        from harness_keys import isolate_environment
        env = isolate_environment(os.environ)
    return TaskProcess(command, cwd=str(cwd), env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", bufsize=1, creationflags=FLAGS,
                            start_new_session=os.name != "nt")


def _readers(proc):
    events = queue.Queue()
    threads = []
    for name in ("stdout", "stderr"):
        def read(stream=getattr(proc, name), label=name):
            try:
                for line in stream:
                    events.put((label, line))
            finally:
                stream.close()
                events.put((label, None))
        worker = threading.Thread(target=read, daemon=True)
        worker.start()
        threads.append(worker)
    return events, threads


def codex_usage_before_resume(session, home=None):
    """Read the last native total before dispatch, including any intervening native turns."""
    from datetime import datetime, timezone
    location = Path(home or os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        ident = uuid.UUID(session)
        if str(ident) != session:
            return {}
        born = datetime.fromtimestamp((ident.int >> 80) / 1000, tz=timezone.utc)
        folders = {location / "sessions" / d.strftime("%Y/%m/%d") for d in (born, born.astimezone())}
        pattern = "*-" + session + ".jsonl"
        file = next((p for folder in folders for p in folder.glob(pattern)), None)
        if file is None:
            file = next((location / "sessions").glob("*/*/*/" + pattern), None)
        if file is None:
            return {}
        with file.open("rb") as source:
            source.seek(0, 2)
            start = max(0, source.tell() - 1024 * 1024)
            source.seek(start)
            if start:
                source.readline(1024 * 1024)
            lines = source.read(1024 * 1024).splitlines()
        for raw in reversed(lines):
            if b'"token_count"' not in raw:
                continue
            event = json.loads(raw)
            payload = event.get("payload") or {}
            if event.get("type") == "event_msg" and payload.get("type") == "token_count":
                counters = (payload.get("info") or {}).get("total_token_usage")
                if isinstance(counters, dict):
                    result = dict.fromkeys(TOKEN_FIELDS)
                    StreamingExecutor._usage_add(result, counters)
                    return result
    except (OSError, ValueError, OverflowError, TypeError):
        pass
    return {}


def codex_turn_usage(total, before):
    return {key: value - before[key] if type(value) is int and
            type(before.get(key)) is int and value >= before[key] else None
            for key, value in total.items()}


class StreamingExecutor:
    """runner_override uses this signature: (selection, cwd, prompt, emit,
    cancel_event, read_only=False, on_native_session=None, on_handoff=None) -> result dict.
    The engine, never an executor, owns CallLedger begin/finish.
    """
    def __init__(self, workbuddy_config=None):
        self.workbuddy_config = workbuddy_config

    def __call__(self, selection, cwd, prompt, emit, cancel_event, *,
                 read_only=False, on_native_session=None, resume_id="", prepared_context=False, on_dispatch=None, on_handoff=None):
        host, model, effort = (selection[k] for k in ("host", "model", "effort"))
        from project_memory_priority import GUIDE, enabled
        if not prepared_context and host != "local" and enabled(Path(cwd)):
            prompt = GUIDE + "\n\n" + prompt
        if host=="claude" or (host=="gemini" and prepared_context):
            from cli_dialogue import run
            return run(selection,cwd,prompt,emit,cancel_event,read_only=read_only,resume_id=resume_id,
                       bind=on_native_session,on_dispatch=on_dispatch,on_handoff=on_handoff)
        if read_only and not (prepared_context and (resume_id or host=="opencode")):
            prompt = "只读独立审查：不得修改任何文件、不得运行写入命令。\n" + prompt
        if host == "workbuddy":
            return self._workbuddy(selection, cwd, prompt, emit, cancel_event)
        if host == "local":
            emit("tool", "请求本机 Ollama\n")
            with httpx.Client(timeout=180, trust_env=False) as client:
                response = client.post("http://127.0.0.1:11434/api/generate",
                                       json=dict(model=model, prompt=prompt, stream=False))
                response.raise_for_status()
                data = response.json()
            output = str(data.get("response") or "")
            emit("stdout", output)
            return dict(ok=not cancel_event.is_set(), output=output, usage={
                "input_tokens": data.get("prompt_eval_count"), "output_tokens": data.get("eval_count")})
        env = stage_executors._opencode_proxy_env()
        bound_output = None
        if host == "codex":
            from workbench_health import guard_codex
            guard_codex()
            executable = shutil.which("codex.cmd") or shutil.which("codex")
            if not executable:
                raise FileNotFoundError("Codex CLI 未安装")
            command = [executable, "exec", "--json", "--skip-git-repo-check", "-s",
                       "read-only" if read_only else "workspace-write", "-C", str(cwd),
                       "-m", model, "-c", "mcp_servers={}", "-c",
                       f'model_reasoning_effort="{effort}"', "-"]
            if resume_id:
                if not re.fullmatch(r"[a-fA-F0-9-]{32,36}",resume_id):
                    raise ValueError("Codex 会话标识无效")
                command = [executable,"exec","-s","read-only" if read_only else "workspace-write",
                           "-C",str(cwd),"resume","--json","--skip-git-repo-check","-m",model,
                           "-c","mcp_servers={}","-c",f'model_reasoning_effort="{effort}"',resume_id,"-"]
        elif host == "opencode":
            if resume_id:
                from opencode_observer import require_session
                require_session(cwd, resume_id)
            switch = stage_executors.mss.build_switch_spec("opencode", "worker", model, effort)
            command = [stage_executors.resolve_opencode_cli(), "run", "--format", "json",
                       *switch["cli_args"], *(["--session", resume_id] if resume_id else []), "--", prompt]
            if read_only:
                env["OPENCODE_PERMISSION"] = dumps({"*": "deny", "read": "allow", "glob": "allow", "grep": "allow"})
        elif host == "gemini":
            from harness_keys import BoundOutput, launch_env
            base = env
            env = launch_env(host, base)
            bound_output = BoundOutput(host, base, env)
            from cli_dialogue import executable as host_command
            gemini_command = host_command("gemini")
            # Claim the fresh session before the CLI can publish its first native usage row.
            gemini_session = str(uuid.uuid4())
            if on_native_session:
                on_native_session(gemini_session)
            command = [*gemini_command, "--session-id", gemini_session, "--model", model, "--output-format", "stream-json",
                       "--approval-mode", "default"]
        else:
            raise ValueError("不支持的执行宿主")
        before = codex_usage_before_resume(resume_id) if host == "codex" and resume_id else None
        native_confirmed = False
        turn_completed = False
        proc = _spawn(command, cwd, env)
        events, readers = _readers(proc)
        if on_dispatch:
            on_dispatch()
        if host in ("codex", "gemini"):
            def write_prompt():
                try:
                    if host == "gemini":
                        proc.stdin.reconfigure(newline="")
                    proc.stdin.write(prompt)
                    proc.stdin.close()
                except (OSError, ValueError):
                    return
                if on_handoff:
                    on_handoff()
            threading.Thread(target=write_prompt, daemon=True).start()
        else:
            proc.stdin.close()
            if on_handoff:
                on_handoff()  # OpenCode received the prompt in the launched command.
        output, errors = [], []
        usage = {k: None for k in TOKEN_FIELDS}
        seen_usage = set()
        open_code_missing_write = False
        item_lengths = {}
        ended = set()
        started = time.monotonic()
        failure = ""
        reconnect_error = ""
        unavailable = ""
        try:
            while len(ended) < 2:
                if cancel_event.is_set():
                    failure = "用户取消运行"
                    break
                if time.monotonic() - started > 1800:
                    failure = "执行超时，结果未知"
                    break
                try:
                    stream, line = events.get(timeout=0.1)
                except queue.Empty:
                    continue
                if line is None:
                    ended.add(stream)
                    continue
                if stream == "stderr":
                    if bound_output:
                        line = bound_output.clean(line)
                    errors.append(line)
                    emit("stderr", line)
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    emit("tool", bound_output.clean(line) if bound_output else line)
                    continue
                kind = event.get("type", "")
                if host == "gemini" and kind == "init" and event.get("session_id") != gemini_session:
                    raise ValueError("Gemini 初始化了不同的原生会话")
                if kind == "thread.started" and host == "codex":
                    sid = event.get("thread_id", "")
                    if resume_id and sid != resume_id:
                        raise ValueError("Codex 恢复了不同的原生会话")
                    if on_native_session:
                        on_native_session(sid)
                    native_confirmed = bool(sid)
                if kind in ("error", "turn.failed"):
                    detail = event.get("error") or event.get("message") or event
                    message = dumps(detail) if isinstance(detail, dict) else str(detail)
                    if bound_output:
                        message = bound_output.clean(message)
                    if host=="opencode" and not output:
                        if "provider.no-route" in message or "Model unavailable" in message or "Variant unavailable" in message:
                            unavailable = "OpenCode 无法使用所选模型或强度。"
                        elif "Workspace access denied" in message:
                            unavailable = "OpenCode 服务拒绝此工作区访问所选模型。"
                    if host == "codex" and kind == "error" and message.startswith("Reconnecting..."):
                        reconnect_error = message
                    else:
                        failure = message
                    emit("stderr", message + "\n")
                text, channel = "", "stdout"
                if host == "codex":
                    item = event.get("item") or {}
                    itype = item.get("type")
                    if itype in ("agent_message", "reasoning"):
                        text = str(item.get("text") or "")
                        channel = "thinking" if itype == "reasoning" else "stdout"
                        # Item updates can be cumulative; only emit the new suffix.
                        identity = (item.get("id"), itype)
                        previous = item_lengths.get(identity, "")
                        item_lengths[identity] = text
                        text = text[len(previous):] if text.startswith(previous) else text
                    elif item:
                        channel, text = "tool", dumps(item) + "\n"
                    if kind == "turn.completed":
                        turn_completed = True
                        reconnect_error = ""
                    raw_usage = event.get("usage")
                    if isinstance(raw_usage, dict) and kind == "turn.completed":
                        self._usage_add(usage, raw_usage)
                elif host == "opencode":
                    part = event.get("part") or {}
                    ident = event.get("sessionID") or part.get("sessionID")
                    if ident and on_native_session and not native_confirmed:
                        on_native_session(ident)
                        native_confirmed = ident
                    if native_confirmed and ident and ident != native_confirmed:
                        raise ValueError("OpenCode 事件属于其他会话")
                    if kind in ("text", "reasoning"):
                        text = str(part.get("text") or event.get("text") or "")
                        channel = "thinking" if kind == "reasoning" else "stdout"
                    elif kind in ("tool_use", "tool", "step_start"):
                        channel, text = "tool", dumps(part) + "\n"
                    if kind == "step_finish":
                        turn_completed = True
                        identity = part.get("id") or digest(event)
                        if identity not in seen_usage:
                            seen_usage.add(identity)
                            tokens = part.get("tokens") or {}
                            cache = tokens.get("cache") or {}
                            if type(cache.get("write")) is not int or cache["write"] < 0:
                                open_code_missing_write = True
                            self._usage_add(usage, dict(input_tokens=tokens.get("input"),
                                                       output_tokens=tokens.get("output"),
                                                       reasoning_tokens=tokens.get("reasoning"),
                                                       cache_read_tokens=cache.get("read"),
                                                       cache_write_tokens=cache.get("write")))
                else:
                    if kind == "message" and event.get("role") == "assistant":
                        text = str(event.get("content") or "")
                    elif kind in ("tool_use", "tool_result", "init"):
                        channel, text = "tool", dumps(event) + "\n"
                    elif kind == "result":
                        stats = event.get("stats") or {}
                        self._usage_add(usage, dict(input_tokens=stats.get("input_tokens"),
                                                   output_tokens=stats.get("output_tokens")))
                        if event.get("error"):
                            failure = bound_output.clean(dumps(event["error"]))
                if text and bound_output:
                    text = bound_output.feed(text) if channel == "stdout" else bound_output.clean(text)
                if text:
                    emit(channel, text)
                    if channel == "stdout":
                        output.append(text)
            if bound_output:
                tail = bound_output.finish()
                if tail:
                    emit("stdout", tail)
                    output.append(tail)
            code = proc.wait(timeout=5) if len(ended) == 2 else None
        finally:
            kill_process_tree(proc)
            for worker in readers:
                worker.join(2)
        if open_code_missing_write:
            usage["cache_write_tokens"] = None
        if host == "codex" and prepared_context and not (native_confirmed and turn_completed):
            failure = failure or "Codex 原生会话或完成事件未确认，结果未知"
        if host == "opencode" and prepared_context and not (native_confirmed and turn_completed):
            failure = failure or "OpenCode 未确认本轮完成，需检查原生会话"
        if before is not None:
            usage = codex_turn_usage(usage, before)
        failure = failure or reconnect_error
        return dict(ok=code == 0 and not failure and not cancel_event.is_set(), output="".join(output),
                    stderr="".join(errors), error=failure or ("" if code == 0 else "".join(errors) or f"{host} exit={code}"),
                    unavailable=unavailable, usage=usage, cancelled=cancel_event.is_set(), result_unknown=bool(reconnect_error) or "结果未知" in failure)

    @staticmethod
    def _usage_add(target, source):
        for key in TOKEN_FIELDS:
            value = source.get(key)
            if key == "cache_read_tokens" and value is None:
                value = source.get("cached_input_tokens")
            if key == "reasoning_tokens" and value is None:
                value = source.get("reasoning_output_tokens")
            if type(value) is int and value >= 0:
                target[key] = (target[key] or 0) + value

    def _workbuddy(self, selection, cwd, prompt, emit, cancel_event):
        # Existing host adapters use an external ledger to avoid double accounting.
        # Gateway message chunks are forwarded immediately through a list sink.
        emit("tool", "连接 WorkBuddy ACP\n")
        class Chunks(list):
            def append(self, value):
                super().append(value)
                emit("stdout", value)
        client = None
        sent = False
        configuring = False
        try:
            stage_executors._check_cancel(cancel_event)
            base_url, auth_nonce = stage_executors.discover_gateway()
            client = stage_executors.WorkbuddyGatewayAcp(base_url, auth_nonce, cancel_event=cancel_event)
            client.chunks = Chunks()
            deadline = time.monotonic() + 180
            client.wait_until_idle(deadline=deadline)
            client.connect(deadline=deadline)
            client.initialize(deadline=deadline)
            sid = client.new_session(str(cwd), deadline=deadline)
            configuring = True
            client.set_config(sid, "model", selection["model"], 3, deadline=deadline)
            client.set_config(sid, "thought_level", stage_executors.mss.workbuddy_thought_level(selection["effort"]),
                              4, deadline=deadline)
            if cancel_event.is_set():
                return dict(ok=False, cancelled=True, output="", error="用户取消运行")
            sent = True
            result = client.prompt(sid, prompt, deadline=deadline)
            ok, error = stage_executors._classify_workbuddy_result(result.get("stopReason"), result.get("_meta"), client.chunks)
            return dict(ok=ok, output="".join(client.chunks), error=error, usage={}, cancelled=cancel_event.is_set())
        except Exception as exc:
            if cancel_event.is_set():
                return dict(ok=False, cancelled=True, output="".join(client.chunks) if client else "",
                            error="用户取消运行", result_unknown=sent)
            if sent:
                return dict(ok=False, output="".join(client.chunks), error=str(exc), result_unknown=True)
            if configuring:
                return dict(ok=False, output="", error=str(exc))
            reason = type(exc).__name__
        finally:
            if client:
                client.close()

        if cancel_event.is_set():
            return dict(ok=False, cancelled=True, output="", error="用户取消运行")
        emit("tool", "Gateway 不可用，转为宿主原生适配器\n")
        config = self.workbuddy_config() if self.workbuddy_config else {}
        try:
            result = stage_executors.run_workbuddy_fallback(
                cwd, dict(selection, prompt=prompt, stage_id="v6", goal_id="v6"), None,
                reason=reason, ledger=object(), call_id=uuid.uuid4().hex,
                wb_home=config.get("home") or stage_executors.DEFAULT_WB_HOME,
                wb_profile=config.get("profile") or stage_executors.DEFAULT_WB_PROFILE,
                cancel_event=cancel_event,
            )
        except stage_executors.StageInterrupted:
            return dict(ok=False, cancelled=True, output="", error="用户取消运行")
        if result.get("output"):
            emit("stdout", result["output"])
        if result.get("error"):
            emit("stderr", result["error"])
        return result


def review_payload(stage, evidence):
    return dict(goal=stage["prompt"], expected_artifacts=stage["expected_artifacts"],
                files=evidence["files"], diff=evidence["diff"])


class RunManager:
    def __init__(self, store, bus=None, *, runner_override=None, inherited_roots=None):
        self.inherited_roots = inherited_roots
        self.store = store
        self.bus = bus or EventBus()
        self.executor = runner_override or StreamingExecutor(store.cards.get_workbuddy_config)
        self.lock = threading.RLock()
        self.threads = {}
        self.cancel_events = {}
        self._cancel_lock = threading.Lock()
        self._cancel_watcher = None
        for run in store.list_runs():
            if run.get("pending_acceptance"):
                try:
                    with worktree_runner.acceptance_lock(store.project):
                        self._settle_acceptance(run["run_id"])
                except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError):
                    # Keep the durable intent. One unavailable branch or database
                    # must not prevent opening other runs; verdict can retry it.
                    pass
                continue
            if any(s["state"] in ("running", "reviewing") for s in run["stages"]):
                self._recover_if_unowned(run["run_id"])

    def _worker_lock(self, run_id):
        path = self.store.directory / ("worker-" + digest(run_id) + ".lock")
        return worktree_runner._workbench_file_lock(path, "任务执行", wait=False)

    def _recover_if_unowned(self, run_id):
        with self._worker_lock(run_id) as acquired:
            if acquired:
                self.store.mark_interrupted(run_id)

    def reopen(self):
        for run_id in self.store.active_run_ids():
            self._recover_if_unowned(run_id)

    def _watch_cancellations(self):
        while True:
            with self._cancel_lock:
                active = {rid: event for rid, event in self.cancel_events.items() if not event.is_set()}
                if not active:
                    self._cancel_watcher = None
                    return
            try:
                for rid in self.store.cancelled_run_ids(active):
                    # Keep the event from this snapshot; a retry gets a different event.
                    active[rid].set()
            except sqlite3.OperationalError:
                # The committed request remains in SQLite for the next read.
                pass
            time.sleep(.2)

    @contextmanager
    def _execution_slot(self, run_id):
        # Check existence before creating a persistent lock file for a caller-supplied ID.
        self.store.get_run(run_id)
        held = ExitStack()
        with ExitStack() as on_error:
            on_error.callback(held.close)
            if not held.enter_context(self._worker_lock(run_id)):
                raise ValueError("该任务已有阶段正在执行或复审")

            def launch(target, *args):
                cancel = threading.Event()
                def execute():
                    with held:
                        try:
                            target(*args, cancel)
                        finally:
                            with self._cancel_lock:
                                del self.cancel_events[run_id]
                worker = threading.Thread(target=execute, daemon=True)
                with self._cancel_lock:
                    self.cancel_events[run_id] = cancel
                    self.threads[run_id] = worker
                    try:
                        if self._cancel_watcher is None:
                            watcher = threading.Thread(target=self._watch_cancellations, daemon=True)
                            watcher.start()
                            self._cancel_watcher = watcher
                        worker.start()
                    except RuntimeError:
                        del self.threads[run_id]
                        del self.cancel_events[run_id]
                        raise
                # The worker now owns the handle, including while it saves the outcome.
                on_error.pop_all()

            yield launch

    def _update(self, run_id, change, **options):
        run = self.store.mutate_run(run_id, change, **options)
        self.bus.publish("run_updated", {"run": run})
        return run

    @staticmethod
    def _stage(run, sid):
        stage = next((s for s in run["stages"] if s["stage_id"] == sid), None)
        if not stage:
            raise KeyError("阶段不存在")
        return stage

    @staticmethod
    def _derive(run):
        states = {s["state"] for s in run["stages"]}
        if run["state"] == "cancelled":
            return
        if "running" in states:
            run["state"] = "running"
        elif "reviewing" in states:
            run["state"] = "reviewing"
        elif "pending_recovery" in states:
            run["state"] = "pending_recovery"
        elif "failed" in states:
            run["state"] = "failed"
        elif "rejected" in states:
            run["state"] = "rejected"
        elif states == {"accepted"}:
            run["state"] = "accepted"
        elif "submitted" in states:
            run["state"] = "submitted"
        else:
            run["state"] = "queued"
        ready = {s["stage_id"] for s in run["stages"] if s["state"] == "accepted"}
        for s in run["stages"]:
            if s["state"] in ("waiting", "ready"):
                s["state"] = "ready" if set(dependencies(s)) <= ready else "waiting"

    def create(self, data):
        if data.get("isolate_worktree", True) and not (self.store.project / ".git").exists():
            raise ValueError("Worktree 分支隔离需要 Git 仓库。请选择仓库根目录，或关闭隔离后在原目录执行。")
        run = self.store.create_run(data)
        self.bus.publish("run_updated", {"run": run})
        if run["auto_start"]:
            self.start(run["run_id"])
        return self.store.get_run(run["run_id"])

    def start(self, run_id, stage_id=None, allow_failover=None):
        with self.lock, self._execution_slot(run_id) as launch:
            if run_id in self.threads and self.threads[run_id].is_alive():
                raise ValueError("该任务已有阶段正在执行")
            run = self.store.get_run(run_id)
            if run["state"] in ("cancelled", "accepted") or run.get("worktree_closed"):
                raise ValueError("任务当前状态不能派发")
            if not stage_id and run["state"] in ("rejected", "pending_recovery"):
                raise ValueError("请先处理退回或待恢复的阶段")
            if stage_id:
                stage = self._stage(run, stage_id)
                if stage["state"] != "ready":
                    raise ValueError("阶段尚未就绪或已经执行")
                ready = {s["stage_id"] for s in run["stages"] if s["state"] == "accepted"}
                if not set(dependencies(stage)) <= ready:
                    raise ValueError("上游阶段尚未验收通过")
            if allow_failover is not None:
                self._update(run_id, lambda r: r.update(allow_failover=bool(allow_failover)))
            launch(self._run, run_id, stage_id)
        return self.store.get_run(run_id)

    def wait(self, run_id, timeout=30):
        worker = self.threads.get(run_id)
        if worker:
            worker.join(timeout)
            if worker.is_alive():
                raise TimeoutError("任务仍在运行")
        return self.store.get_run(run_id)

    def _implementation_call(self, run_id, stage_id, call_id):
        if not call_id:
            return None
        try:
            call = self.store.ledger.get(call_id)
        except ValueError:
            return None
        meta = call["metadata"]
        return call if meta["task_id"] == f"{run_id}:{stage_id}" and meta["phase"] == "implement" else None

    def recover(self, run_id, stage_id, data):
        """Explicit replay or evidence recovery, retaining the previous attempt."""
        action, notes = data.get("action"), data.get("notes", "")
        if action not in ("retry", "submit"):
            raise ValueError("恢复操作须为 retry 或 submit")
        if not isinstance(notes, str) or not notes.strip() or len(notes) > 32768:
            raise ValueError("请填写重做要求或产物核对说明（不超过 32K）")
        with self.lock, self._execution_slot(run_id) as launch:
            run = self.store.get_run(run_id)
            stage = self._stage(run, stage_id)
            if stage["state"] not in ("failed", "rejected", "pending_recovery", "cancelled") and not (
                    run["state"] == "cancelled" and stage["state"] == "submitted"):
                raise ValueError("此阶段不需要恢复")
            if type(data.get("expected_attempt")) is not int or data["expected_attempt"] != stage.get("attempt", 1):
                raise ValueError("阶段轮次已改变，请刷新后再操作")
            if run.get("worktree_closed"):
                raise ValueError("隔离工作区已关闭，请新建任务")
            if run["worktree_path"] and not Path(run["worktree_path"]).is_dir():
                raise ValueError("隔离工作区不存在，请先恢复原目录")
            accepted = {s["stage_id"] for s in run["stages"] if s["state"] == "accepted"}
            if not set(dependencies(stage)) <= accepted:
                raise ValueError("上游阶段尚未验收通过")
            if (action == "submit" and stage["state"] == "cancelled"
                    and stage.get("interrupted_from") in ("ready", "waiting")):
                raise ValueError("此阶段尚未执行，不能恢复为待验收，请选择重新执行")
            downstream = {stage_id}
            while True:
                more = {s["stage_id"] for s in run["stages"] if set(dependencies(s)) & downstream}
                if more <= downstream:
                    break
                downstream |= more
            if any(s["stage_id"] != stage_id and s["stage_id"] in downstream and
                   s["state"] not in ("waiting", "ready", "cancelled") for s in run["stages"]):
                raise ValueError("下游已有执行结果，请新建任务重做以保留已有验收记录")
            receipt = stage.get("dispatch_receipt") or {}
            reopened = stage["state"] == "submitted" or stage.get("interrupted_from") == "reviewing"
            call_id = stage.get("call_id", "")
            original = {item["path"]: item.get("sha256") for item in stage.get("changed_files", [])}
            if action == "submit":
                if stage["state"] not in ("failed", "pending_recovery", "cancelled", "submitted"):
                    raise ValueError("退回阶段须重新执行")
                if reopened:
                    # Legacy completed submissions and previously verified recoveries can reopen.
                    call = self._implementation_call(run_id, stage_id, call_id)
                    recovered = (receipt.get("call_id") == call_id and receipt.get("handed_off") and
                                 receipt.get("attempt") == stage.get("attempt", 1) and
                                 any(log.get("action") == "submit" and log.get("call_id") == call_id and
                                     log.get("attempt") == stage.get("attempt", 1)
                                     for log in stage.get("recovery_log", [])))
                    if (not call or not stage.get("handoff_sha256") or
                            ((call.get("result") or {}).get("outcome") != "completed" and not recovered)):
                        raise ValueError("缺少已完成的原调用回执，不能恢复为待验收")
                else:
                    before = receipt.get("before")
                    if (not receipt.get("handed_off") or receipt.get("attempt") != stage.get("attempt", 1) or
                            not receipt.get("call_id") or (call_id and call_id != receipt["call_id"]) or
                            not isinstance(before, dict) or not stage["expected_artifacts"] or
                            set(before) != set(stage["expected_artifacts"])):
                        raise ValueError("未确认本轮派发或缺少产物基线，不能恢复为待验收，请选择重新执行")
                    call_id = receipt["call_id"]
                    if not self._implementation_call(run_id, stage_id, call_id):
                        raise ValueError("找不到本轮派发回执对应的调用，须重新执行")
                    if stage["state"] == "failed" and not all(original.get(p) for p in stage["expected_artifacts"]):
                        raise ValueError("失败阶段缺少原调用的产物证据，须重新执行")
            try:
                evidence = self.diff(run_id)
                artifacts = inspect_artifacts(Path(run["worktree_path"] or self.store.project),
                                              stage["expected_artifacts"]) if action == "submit" else {}
            except PermissionError as exc:
                failure = self._read_failure(exc)
                self._update(run_id, lambda r: self._stage(r, stage_id).update(evidence_failure=failure))
                raise ValueError("当前进程无法读取产物，请解除文件占用或恢复读权后重试") from exc
            if action == "submit":
                if reopened:
                    if stage["handoff_sha256"] != digest({"files": evidence["files"], "diff": evidence["diff"]}):
                        raise ValueError("现有产物与原提交记录的哈希不一致")
                else:
                    if not any(sha != before[rel] for rel, sha in artifacts.items()):
                        raise ValueError("本轮未产生可核验的产物变化，须重新执行")
                    if any(original.get(rel) and sha != original[rel] for rel, sha in artifacts.items()):
                        raise ValueError("现有产物与原调用记录的哈希不一致")
            record = dict(action=action, notes=notes.strip(), from_state=stage["state"],
                          previous_error=stage.get("error", ""), at=now(), attempt=stage.get("attempt", 1),
                          call_id=call_id)
            if action == "submit":
                record["artifacts"] = artifacts
                if stage.get("evidence_failure"):
                    record["evidence_failure"] = stage["evidence_failure"]
            def change(r):
                s = self._stage(r, stage_id)
                if action == "retry":
                    snapshot = {k: v for k, v in s.items() if k not in ("attempt_history", "recovery_log")}
                    snapshot["archived_at"] = record["at"]
                    s.setdefault("attempt_history", []).append(snapshot)
                    s.update(attempt=s.get("attempt", 1) + 1, state="ready", call_id="", duration_ms=None,
                             output="", stderr="", error="", applied_config=None, failover_attempts=[],
                             usage={**{k: None for k in TOKEN_FIELDS}, "quality": "unknown"},
                             handoff_sha256="", changed_files=[], review=None, verdict_notes="",
                             accepted_evidence_sha256="", interrupted_from="", input_audit=None,
                             evidence_failure=None, acceptance_receipt=None, dispatch_receipt=None,
                             retry_context=dict(notes=notes.strip(), verdict_notes=snapshot.get("verdict_notes", ""),
                                                previous_error=snapshot.get("error", ""),
                                                previous_output=snapshot.get("output", "")[-8000:]))
                else:
                    s.update(state="submitted", error="", review=None, call_id=call_id, changed_files=evidence["files"],
                             handoff_sha256=digest({"files": evidence["files"], "diff": evidence["diff"]}))
                s.setdefault("recovery_log", []).append(record)
                r["evidence"] = evidence
                if r["state"] == "cancelled":
                    r["state"] = "queued"
                    for other in r["stages"]:
                        if other["state"] == "cancelled" and other.get("interrupted_from") in ("waiting", "ready"):
                            other.update(state="waiting", error="")
                self._derive(r)
            self._update(run_id, change)
            if action == "retry":
                launch(self._run, run_id, stage_id)
            return self.store.get_run(run_id)

    def _run(self, run_id, stage_id, cancel):
        current_sid = stage_id
        try:
            run = self.store.get_run(run_id)
            if not run.get("base_commit") and (self.store.project / ".git").exists():
                base = worktree_runner._git(self.store.project, "rev-parse", "HEAD").stdout.strip()
                branch = worktree_runner._git(self.store.project, "branch", "--show-current").stdout.strip()
                self._update(run_id, lambda r: r.update(base_commit=base, original_branch=branch))
            if run["isolate_worktree"] and not run["worktree_path"]:
                worktree = worktree_runner.create_task_worktree(self.store.project, run_id)
                self._update(run_id, lambda r: r.update(worktree_path=worktree["path"], worktree_branch=worktree["branch"]))
            while not cancel.is_set():
                run = self.store.get_run(run_id)
                candidate = self._stage(run, stage_id) if stage_id else next((s for s in run["stages"] if s["state"] == "ready"), None)
                if not candidate or candidate["state"] != "ready":
                    break
                current_sid = candidate["stage_id"]
                self._execute_stage(run, candidate, cancel)
                updated = self.store.get_run(run_id)
                if self._stage(updated, current_sid)["state"] not in ("submitted", "accepted"):
                    break
                if stage_id or not run["auto_start"]:
                    break
        except Exception as exc:
            def fail(r):
                if r["state"] == "cancelled":
                    return
                s = self._stage(r, current_sid) if current_sid else next((s for s in r["stages"] if s["state"] in ("ready", "running")), r["stages"][0])
                s.update(state="failed", error=f"{type(exc).__name__}: {exc}")
                self._derive(r)
            self._update(run_id, fail)

    def _call(self, run, stage, prompt, cancel, *, read_only=False, context_blocks=None, followup=""):
        logical_id = "call-" + uuid.uuid4().hex
        attempts = []
        chunks, errors = [], []
        rid, sid = run["run_id"], stage["stage_id"]
        def emit(stream, text):
            text = str(text)
            if stream == "stdout":
                chunks.append(text)
            elif stream == "stderr":
                errors.append(text)
            self.bus.publish("run_chunk", dict(run_id=rid, stage_id=sid, attempt=stage.get("attempt", 1),
                                              stream=stream, text=text, ts=now()))
        def execute(selection):
            cid = logical_id + "-" + str(len(attempts) + 1)
            # Gate and ledger reservation share the project lock; concurrent V6
            # starts see the in-progress invocation before they can pass a limit.
            turn = None
            forwarded = prompt
            options = {}
            cwd = Path(run["worktree_path"] or self.store.project)
            if cancel.is_set():
                return dict(ok=False, cancelled=True, error="用户取消运行")
            hosts = self.store.hosts()
            with self.store.pool_guard():
                if cancel.is_set():
                    return dict(ok=False, cancelled=True, error="用户取消运行")
                gate = self.store.gate_with_hosts(hosts, **{k:selection[k] for k in ("host","model","effort","account_ref")})
                if not gate["allow"]:
                    return dict(ok=False, error=gate["reason"])
                if context_blocks is not None and selection["host"] == "codex" and isinstance(self.executor, StreamingExecutor):
                    from task_dialogue import Turn
                    from project_memory_priority import GUIDE, enabled
                    blocks = dict(context_blocks)
                    if enabled(cwd):
                        blocks["memory-route"] = GUIDE
                    try:
                        turn = Turn(self.store, f"{rid}:{sid}", "codex", selection["model"], followup, blocks,
                                    role="implement", scope=dumps([str(cwd.resolve()),selection["account_ref"],"workspace-write"]))
                    except ValueError as exc:
                        return dict(ok=False, error=str(exc), result_unknown=True)
                    forwarded = turn.prompt
                    options = dict(resume_id=turn.native, prepared_context=True)
                self.store.ledger.begin(cid, dict(task_id=f"{rid}:{sid}", phase="review" if read_only else "implement",
                        attempt=len(attempts) + 1, agent=selection["host"], model=selection["model"],
                        usage_profile="v6-native-stream", record_origin="instrumented", prompt_digest=digest(forwarded)))
            if not read_only:
                # Keep a reservation separate from proof that the executor got the prompt.
                try:
                    before = self._artifacts_before(cwd, stage["expected_artifacts"])
                except (OSError, ValueError):
                    before = None  # Dispatch can proceed, but recovery must not guess.
                reservation = dict(call_id=cid, attempt=stage.get("attempt", 1), handed_off=False, before=before)
                self._update(rid, lambda r: self._stage(r, sid).update(dispatch_receipt=reservation))

            def handoff():
                if read_only:
                    return
                def confirm(r):
                    receipt = self._stage(r, sid).get("dispatch_receipt") or {}
                    if receipt.get("call_id") == cid and receipt.get("attempt") == stage.get("attempt", 1):
                        receipt["handed_off"] = True
                self._update(rid, confirm)

            started = time.monotonic()
            try:
                def bind(ident):
                    if turn:
                        turn.bind(ident)
                    self.store.set_value("native_owner:" + ident, cid)

                def publish(stream, chunk):
                    if turn and stream == "stdout":
                        turn.visible(chunk)
                    emit(stream, chunk)

                result = self.executor(selection, cwd, forwarded, publish, cancel,
                                       read_only=read_only, on_native_session=bind, on_handoff=handoff, **options)
                if not isinstance(result, dict):
                    raise ValueError("执行器返回值不是对象")
                if result.get("ok") is True:
                    handoff()
            except Exception as exc:
                result = dict(ok=False, output="", error=f"{type(exc).__name__}: {exc}")
            if cancel.is_set() or self.store.cancelled_run_ids([rid]):
                cancel.set()
                result = dict(result, ok=False, cancelled=True, error="用户取消运行")
            if turn:
                if not result.get("ok"):
                    result["result_unknown"] = True
                turn.finish("completed" if result.get("ok") else "unknown", result.get("usage"))
            duration = round((time.monotonic() - started) * 1000)
            attempts.append((cid, result, duration, dict(selection)))
            return result
        route = route_with_failover(self.store.project, host=stage["host"], model=stage["model"], effort=stage["effort"],
                                    allow_failover=run["allow_failover"] and not read_only, execute=execute,
                                    logical_call_id=logical_id, gate=self.store.gate, pool=self.store)
        for cid, result, duration, selection in attempts:
            usage = result.get("usage") or {}
            obs = [dict(id=cid + ":" + k, metric=k,
                        value=usage.get(k) if type(usage.get(k)) is int and usage[k] >= 0 else None,
                        quality="actual" if type(usage.get(k)) is int and usage[k] >= 0 else "unknown",
                        source=selection["host"] + "-native") for k in TOKEN_FIELDS]
            obs.extend([dict(id=cid + ":requests", metric="requests", value=1, quality="actual", source="v6-executor"),
                        dict(id=cid + ":duration", metric="duration_ms", value=duration, quality="actual", source="v6-executor")])
            audit_route = {k: route[k] for k in ("logical_call_id", "requested_config", "applied_config", "failover_attempts")}
            self.store.ledger.finish(cid, "interrupted" if cancel.is_set() else "completed" if result.get("ok") else "failed",
                                     duration, obs, route=audit_route)
        result = route.get("runner_result") or {}
        result = dict(result, route=route, ok=route["ok"], call_id=attempts[-1][0] if attempts else "",
                      duration_ms=sum(a[2] for a in attempts), stderr="".join(errors) or result.get("stderr", ""),
                      output=result.get("output") or "".join(chunks), error="" if route["ok"] else route["reason"])
        return result

    @staticmethod
    def _artifacts_before(root, paths):
        result = {}
        for rel in dict.fromkeys(paths):
            target = safe_relative(root, rel)
            try:
                target.stat()
            except FileNotFoundError:
                result[rel] = None
            else:
                result.update(inspect_artifacts(root, [rel]))
        return result

    @staticmethod
    def _read_failure(exc):
        return dict(at=now(), operation="read_evidence", process_id=os.getpid(), path=str(exc.filename or ""),
                    errno=exc.errno, winerror=getattr(exc, "winerror", None))

    def _execute_stage(self, run, stage, cancel):
        rid, sid = run["run_id"], stage["stage_id"]
        def claim(r):
            if r["state"] == "cancelled" or self._stage(r, sid)["state"] != "ready":
                raise ValueError("阶段不可重复派发")
            accepted = {s["stage_id"] for s in r["stages"] if s["state"] == "accepted"}
            if not set(dependencies(self._stage(r, sid))) <= accepted:
                raise ValueError("上游阶段尚未验收通过")
            self._stage(r, sid)["state"] = "running"
            self._derive(r)
        self._update(rid, claim)
        prompt = stage["prompt"] + "\n\n预期产物：" + dumps(stage["expected_artifacts"])
        if stage.get("retry_context"):
            prompt += "\n[本轮重做要求：先检查已有文件，在现有产物上修正]\n" + dumps(stage["retry_context"])
        # Snapshot the inputs actually supplied by the workbench, before dispatch.
        folders = {Path(".")}
        for artifact in stage["expected_artifacts"]:
            folder = Path(artifact).parent
            while folder != Path(".") and not (self.store.project / folder).is_dir():
                folder = folder.parent
            folders.add(folder)
        rules = []
        ancestors = self.inherited_roots(self.store.project) if self.inherited_roots else ()
        for folder in sorted(folders):
            effective = resolve_effective_rules(self.store.project, folder.as_posix(), inherited_roots=ancestors)
            rules.append({key: effective[key] for key in ("directory", "sources", "values")})
        prompt += "\n[工作区配置与来源]\n" + dumps(rules)
        blocks = {"goal": stage["prompt"], "expected-artifacts": dumps(stage["expected_artifacts"])}
        blocks.update({"rules/"+rule["directory"]: dumps(rule) for rule in rules})
        audit = dict(at=now(), blocks=[], rules=rules, upstream=dependencies(stage))
        from shared_memory import pinned_context
        from context_policy import memory_budget
        budget = memory_budget(dict(files=stage["context_block_ids"],
                                                      acceptance=audit["upstream"]), stage["prompt"])
        audit["memory_budget"] = budget
        shared = pinned_context(self.store.memory, budget)

        if shared:
            blocks.update({"memory/"+entry["id"]: dumps(entry) for entry in shared})
            audit["shared_memory"] = shared
            prompt += "\n[项目已确认的常驻记忆]\n" + dumps(shared)
        for bid in stage["context_block_ids"]:
            block = self.store.archive.expand(bid)
            blocks["context/"+bid] = block["content"]
            audit["blocks"].append(dict(id=bid, tier=block["tier"], source_ids=block["source_ids"],
                                        label=self.store.get_value("context_source:" + bid, ""),
                                        chars=len(block["content"]), sha256=digest(block["content"])))
            prompt += f"\n[context {bid} tier={block['tier']}]\n{block['content']}"
        for upstream in run["stages"]:
            if upstream["stage_id"] in dependencies(stage):
                content = dumps({
                    "stage_id": upstream["stage_id"], "handoff_sha256": upstream["handoff_sha256"],
                    "changed_files": upstream["changed_files"], "output": upstream["output"]})
                blocks["upstream/"+upstream["stage_id"]] = content
                prompt += "\n[上游已人工验收通过]\n" + content
        self._update(rid, lambda r: self._stage(r, sid).update(input_audit=audit))
        followup = ("请先检查已有产物并按本轮要求修正。\n" + dumps(stage["retry_context"])
                    if stage.get("retry_context") else "请按阶段目标和验收要求执行。")
        result = self._call(run, stage, prompt, cancel, context_blocks=blocks, followup=followup)
        if not result.get("ok") and not cancel.is_set():
            from network_monitor import execution_failure
            execution_failure(stage["host"] if stage["host"] in ("workbuddy","codex","gemini","opencode","local") else "task",
                              result.get("error") or result.get("stderr"))
        evidence_error = ""
        failure = None
        try:
            evidence = self.diff(rid)
        except PermissionError as exc:
            evidence = None
            filename = Path(exc.filename).name if exc.filename else "变更文件"
            failure = self._read_failure(exc)
            evidence_error = f"无法读取产物 {filename}。请核对文件访问权限后恢复验收。"

        def finish(r):
            s = self._stage(r, sid)
            route = result["route"]
            usage = {k: (result.get("usage") or {}).get(k) for k in TOKEN_FIELDS}
            usage = {k: v if type(v) is int and v >= 0 else None for k, v in usage.items()}
            usage["quality"] = "actual" if any(v is not None for v in usage.values()) else "unknown"
            state = "cancelled" if cancel.is_set() or r["state"] == "cancelled" else (
                "submitted" if result["ok"] else "pending_recovery" if route["needs_manual_recovery"] else "failed")
            if evidence_error and state == "submitted":
                state = "pending_recovery"
            s.update(state=state, evidence_failure=failure, call_id=result["call_id"], duration_ms=result["duration_ms"],
                     output=result["output"], stderr=result["stderr"],
                     error=(s.get("error") if state == "cancelled" else "") or evidence_error or result["error"],
                     requested_config=route["requested_config"], applied_config=route["applied_config"],
                     failover_attempts=route["failover_attempts"], usage=usage, changed_files=evidence["files"] if evidence else [],
                     handoff_sha256=digest({"files": evidence["files"], "diff": evidence["diff"]}) if evidence else "")
            if evidence is not None:
                r["evidence"] = evidence
            self._derive(r)
        self._update(rid, finish)

    def cancel(self, run_id, reason="用户停止"):
        with self.lock:
            def change(r):
                if r["state"] in ("accepted", "rejected"):
                    raise ValueError("已验收任务不能取消")
                r["state"] = "cancelled"
                for stage in r["stages"]:
                    if stage["state"] in ("running", "ready", "waiting", "reviewing"):
                        stage.update(interrupted_from=stage["state"], state="cancelled", error=reason)
            run = self._update(run_id, change)
            with self._cancel_lock:
                event = self.cancel_events.get(run_id)
                if event:
                    event.set()
            return run

    def diff(self, run_id, path=""):
        run = self.store.get_run(run_id)
        root = Path(run["worktree_path"] or self.store.project)
        if run.get("cleanup_pending") or run.get("worktree_closed") or not root.exists():
            evidence = run.get("evidence", dict(worktree_branch=run["worktree_branch"], files=[], diff="", content=""))
            # A cached diff is historical evidence, not a view into the live checkout.
            return dict(evidence, diff=self._historical_patch(evidence, path), content="")
        content = ""
        if path:
            target = safe_relative(root, path)
            if target.is_file():
                content = target.read_bytes()[:2_000_000].decode("utf-8", errors="replace")
        base = run.get("base_commit")
        if not base:
            paths = sorted({rel for s in run["stages"] for rel in s["expected_artifacts"]})
            existing = [p for p in paths if safe_relative(root, p).is_file()]
            files = [dict(path=rel, status="文件", sha256=sha, additions=0, deletions=0)
                     for rel, sha in inspect_artifacts(root, existing).items()]
            return dict(worktree_branch=run["worktree_branch"], files=files, diff="", content=content)
        tracked = worktree_runner._git(root, "-c", "core.quotepath=false", "diff", "--name-only", "-z", base).stdout.split("\0")
        untracked = worktree_runner._git(root, "ls-files", "--others", "--exclude-standard", "-z").stdout.split("\0")
        files, patches, patch_ranges = [], [], {}
        offset = 0
        for rel in sorted(set(tracked + untracked) - {""}):
            if rel.split("/")[0] in (".workbench", ".workbench-memory", ".workbench-connector", ".git"):
                continue
            target = safe_relative(root, rel)
            raw = target.read_bytes() if target.is_file() else b""
            previous = subprocess.run(["git", "-C", str(root), "show", f"{base}:{rel}"],
                                      capture_output=True, creationflags=FLAGS, timeout=20)
            old = previous.stdout if previous.returncode == 0 else b""
            status = "D" if not target.exists() else "A" if previous.returncode else "M"
            if b"\0" in old or b"\0" in raw:
                patch = f"Binary files a/{rel} and b/{rel} differ\n"
            else:
                patch = "".join(difflib.unified_diff(old.decode("utf-8", "replace").splitlines(True),
                    raw.decode("utf-8", "replace").splitlines(True), fromfile=f"a/{rel}", tofile=f"b/{rel}"))
            import hashlib
            files.append(dict(path=rel, status=status, sha256=hashlib.sha256(raw).hexdigest() if target.is_file() else None,
                              additions=sum(l.startswith("+") and not l.startswith("+++") for l in patch.splitlines()),
                              deletions=sum(l.startswith("-") and not l.startswith("---") for l in patch.splitlines())))
            if not path or path.replace("\\", "/") == rel:
                patch_ranges[rel] = [offset, offset + len(patch)]
                offset += len(patch) + 1  # The separator in the cached combined diff.

                patches.append(patch)
        return dict(worktree_branch=run["worktree_branch"], files=files, diff="\n".join(patches),
                    content=content, patch_ranges=patch_ranges)

    @staticmethod
    def _historical_patch(evidence, path):
        diff = evidence["diff"]
        if not path:
            return diff
        selected = path.replace("\\", "/")
        files = [item["path"] for item in evidence["files"]]
        if selected not in files or not diff:
            return ""
        ranges = evidence.get("patch_ranges")
        if isinstance(ranges, dict):
            bounds = ranges.get(selected)
            if (isinstance(bounds, list) and len(bounds) == 2 and
                    all(type(n) is int for n in bounds) and 0 <= bounds[0] <= bounds[1] <= len(diff)):
                return diff[bounds[0]:bounds[1]]
            return ""
        # Older caches store one patch per file in order, without offsets.
        # An ambiguous old snapshot is not a license to show the whole task diff.
        starts = []
        for rel in files:
            if "\n" in rel or "\r" in rel:
                return ""
            marker = re.compile(r"(?:\A|(?<=\n\n))(?:" + re.escape(f"--- a/{rel}\n+++ b/{rel}\n") +
                                "|" + re.escape(f"Binary files a/{rel} and b/{rel} differ\n") + ")")
            matches = list(marker.finditer(diff))
            if len(matches) != 1:
                return ""
            starts.append(matches[0].start())
        if not starts or starts != sorted(set(starts)) or starts[0] != 0:
            return ""
        index = files.index(selected)
        end = starts[index + 1] - 1 if index + 1 < len(starts) else len(diff)
        return diff[starts[index]:end]

    def _settle_acceptance(self, run_id):
        """Reconcile the receipt under the project acceptance lock without publishing another merge."""
        run = self.store.get_run(run_id)
        pending = run.get("pending_acceptance")
        if not pending:
            return run
        receipt = pending["receipt"]
        target = receipt["target_branch"]
        ref = "refs/heads/" + target if target else "HEAD"
        repo = self.store.project
        head = worktree_runner._git(repo, "rev-parse", "--verify", ref).stdout.strip()
        integrated = receipt["merge_commit"]
        if head == pending["base"] and head != integrated:
            # A deliberate rewind can also put the branch back at its old tip.
            # Discard an unpublished intent only if the branch log is available
            # and has no record of the prepared commit.
            log = worktree_runner._git(repo, "reflog", "show", "--format=%H", ref).stdout.splitlines()
            if not log or integrated in log:
                raise ValueError("目标分支已回退或缺少可核对的历史，请核对 Git 记录；保留待恢复回执")
            return self._update(run_id, lambda r: r.pop("pending_acceptance"), resolve_acceptance=True)
        if head != integrated and worktree_runner._git(
                repo, "merge-base", "--is-ancestor", integrated, head, check=False).returncode != 0:
            raise ValueError("目标分支未包含待核对的验收提交，请核对分支历史；已保留原回执资料")

        def complete(r):
            stage = self._stage(r, pending["stage_id"])
            stage.update(state="accepted", verdict_notes=pending["notes"], acceptance_receipt=receipt,
                         accepted_evidence_sha256=digest(pending["evidence"]))
            r.update(evidence=pending["evidence"], cleanup_pending=True, cleanup_error="")
            del r["pending_acceptance"]
            self._derive(r)
        try:
            self._update(run_id, complete, resolve_acceptance=True)
        except sqlite3.Error as exc:
            raise ValueError("Git 已完成合并，验收回执待写入；请重试验收或重新打开工作台") from exc
        return self._cleanup(run_id)

    def cleanup(self, run_id):
        with self.lock, worktree_runner.acceptance_lock(self.store.project):
            return self._cleanup(run_id)

    def _cleanup(self, run_id):
        with self.lock:
            run = self.store.get_run(run_id)
            if not run.get("cleanup_pending"):
                if run.get("worktree_closed"):
                    return run
                raise ValueError("当前任务没有待清理的已合并工作树")
            try:
                source = next((s["acceptance_receipt"]["merged_commit"] for s in run["stages"]
                               if (s.get("acceptance_receipt") or {}).get("merged_commit")), None)
                worktree_runner.discard_worktree(self.store.project, run_id, merged=True,
                                                 merged_into=run.get("original_branch"), expected_commit=source)
            except (OSError, subprocess.SubprocessError, worktree_runner.WorktreeError) as exc:
                return self._update(run_id, lambda r: r.update(cleanup_error=str(exc)))
            return self._update(run_id, lambda r: r.update(cleanup_pending=False, cleanup_error="",
                                                          worktree_path="", worktree_closed=True))

    def verdict(self, run_id, stage_id, data):
        action = data.get("action")
        if action not in ("accept", "reject"):
            raise ValueError("验收操作须为 accept 或 reject")
        with self.lock, worktree_runner.acceptance_lock(self.store.project):
            if run_id in self.threads and self.threads[run_id].is_alive():
                raise ValueError("请等待执行或复审完成")
            run = self.store.get_run(run_id)
            had_intent = bool(run.get("pending_acceptance"))
            if had_intent:
                run = self._settle_acceptance(run_id)
            stage = self._stage(run, stage_id)
            previous = stage.get("acceptance_receipt") or {}
            if (action == "accept" and stage["state"] == "accepted"
                    and previous.get("merged_commit") and not data.get("discard_worktree")):
                if data.get("expected_snapshot", previous["snapshot"]) != previous["snapshot"]:
                    raise ValueError("验收快照与已保存的回执不符")
                return self._cleanup(run_id) if run.get("cleanup_pending") and not had_intent else run
            if run.get("worktree_closed"):
                raise ValueError("隔离工作区已关闭，只能查看历史变更。")
            if run["state"] == "cancelled" or stage["state"] != "submitted":
                raise ValueError("只能验收已提交阶段")
            if data.get("discard_worktree") and action != "reject":
                raise ValueError("仅拒绝验收时可以丢弃 Worktree")
            if (run.get("worktree_path") and not Path(run["worktree_path"]).is_dir()
                    and not data.get("discard_worktree")):
                raise ValueError("隔离工作树不存在，请核对工作目录")
            evidence = self.diff(run_id)
            receipt = None
            if action == "accept":
                hashes = inspect_artifacts(Path(run["worktree_path"] or self.store.project),
                                           [*stage["expected_artifacts"], *(data.get("artifact_paths") or [])])
                restored = next((r for r in reversed(stage.get("recovery_log", []))
                                 if r["action"] == "submit" and r.get("attempt") == stage.get("attempt", 1)), {})
                if any(hashes.get(rel) != sha for rel, sha in restored.get("artifacts", {}).items()):
                    raise ValueError("恢复后产物已改变，请重新核对或退回重做")
                snapshot = digest(evidence["files"])
                review = stage.get("review")
                if review and not review.get("stale"):
                    reviewed = digest(review_payload(stage, evidence))
                    if reviewed != review.get("evidence_sha256"):
                        self._update(run_id, lambda r: self._stage(r, stage_id)["review"].update(
                            stale=True, verdict="inconclusive", summary="复审后的文件已改变，请重新核对当前变更。"))
                        raise ValueError("复审后的文件已改变，请刷新变更或重新复审")
                expected = data.get("expected_snapshot", digest(stage.get("changed_files", [])))
                if snapshot != expected:
                    raise ValueError("文件已改变，请刷新变更并重新验收")
                receipt = dict(at=now(), call_id=stage.get("call_id"), artifacts=hashes, snapshot=snapshot,
                               target_branch=run.get("original_branch"))
            if data.get("merge_worktree"):
                if action != "accept" or any(s["state"] != "accepted" for s in run["stages"] if s["stage_id"] != stage_id):
                    raise ValueError("合并前必须验收全部阶段")
                current = worktree_runner._git(self.store.project, "branch", "--show-current").stdout.strip()
                if current != run.get("original_branch"):
                    raise ValueError("原分支已切换，拒绝合并")
                if run["worktree_path"]:
                    receipt["git_blob_ids"] = {rel: worktree_runner._git(Path(run["worktree_path"]), "hash-object",
                        "--path=" + Path(rel).as_posix(), "--", rel).stdout.strip() for rel in receipt["artifacts"]}
                    def verify_snapshot():
                        if digest(self.diff(run_id)["files"]) != snapshot:
                            raise ValueError("文件已改变，请刷新变更并重新验收")
                    def remember(target, base, source, integrated):
                        if target != run.get("original_branch"):
                            raise ValueError("原分支已切换，拒绝合并")
                        receipt.update(merged_commit=source, merge_commit=integrated)
                        def prepare(r):
                            if r != run:
                                raise ValueError("任务已更新，请刷新后重新验收")
                            r["pending_acceptance"] = dict(stage_id=stage_id, base=base, receipt=receipt,
                                                           evidence=evidence, notes=data.get("notes", ""))
                        try:
                            self.store.mutate_run(run_id, prepare)
                        except sqlite3.Error as exc:
                            raise ValueError("验收资料写入失败，本次未更新目标分支，请重试") from exc

                    worktree_runner.merge_task_branch(self.store.project, run_id, verify_snapshot=verify_snapshot,
                                                      before_publish=remember)
                    return self._settle_acceptance(run_id)
            discarded = bool(data.get("discard_worktree") and run["worktree_path"])
            if discarded:
                worktree_runner.discard_worktree(self.store.project, run_id)
            def change(r):
                self._stage(r, stage_id).update(state="accepted" if action == "accept" else "rejected",
                                               verdict_notes=data.get("notes", ""), acceptance_receipt=receipt, accepted_evidence_sha256=digest(evidence))
                r["evidence"] = evidence
                if discarded:
                    r["worktree_path"] = ""
                    r["worktree_closed"] = True
                self._derive(r)
            updated = self._update(run_id, change)
            if action == "accept" and updated["auto_start"] and updated["state"] not in (
                    "pending_recovery", "rejected") and any(s["state"] == "ready" for s in updated["stages"]):
                self.start(run_id)
            return self.store.get_run(run_id)

    def auto_review(self, run_id, stage_id, data):
        with self.lock, self._execution_slot(run_id) as launch:
            if run_id in self.threads and self.threads[run_id].is_alive():
                raise ValueError("任务仍在执行")
            run = self.store.get_run(run_id)
            stage = self._stage(run, stage_id)
            if run.get("worktree_closed"):
                raise ValueError("隔离工作区已关闭，只能查看历史变更。")
            if run["state"] == "cancelled" or stage["state"] != "submitted":
                raise ValueError("请先提交阶段产物")
            applied = stage.get("applied_config") or stage
            host, model = data.get("reviewer_host"), data.get("reviewer_model")
            if not host or not model:
                choices = [e for e in self.store.pool()["entries"] if e["dispatch_allowed"] and
                           (e["host"], e["model"]) != (applied["host"], applied["model"])]
                choices.sort(key=lambda e: e["host"] == applied["host"])
                if not choices:
                    raise ValueError("模型池中没有独立复审端")
                host, model = choices[0]["host"], choices[0]["model"]
            if (host, model) == (applied["host"], applied["model"]):
                raise ValueError("复审端不能与执行端的 host+model 相同")
            def claim_review(r):
                s = self._stage(r, stage_id)
                if r["state"] == "cancelled" or s["state"] != "submitted":
                    raise ValueError("请先提交阶段产物")
                s["state"] = "reviewing"
                self._derive(r)
            self._update(run_id, claim_review)
            def review(cancel):
                try:
                    evidence = self.diff(run_id)
                    payload = review_payload(stage, evidence)
                    sha = digest(payload)
                    prompt = ('独立只读审查以下真实证据，指出缺失与风险。仅返回 JSON：'
                              '{"verdict":"accepted|rejected|inconclusive","summary":"建议及证据"}\n' + dumps(payload))
                    reviewer = dict(stage, host=host, model=model, effort=data.get("reviewer_effort", "high"))
                    result = self._call(run, reviewer, prompt, cancel, read_only=True)
                    text = result["output"]
                    try:
                        parsed = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip()))
                    except ValueError:
                        parsed = {}
                    verdict = parsed.get("verdict", "inconclusive")
                    if verdict not in ("accepted", "rejected", "inconclusive") or not result["ok"]:
                        verdict = "inconclusive"
                    changed_during_review = self.diff(run_id)["files"] != evidence["files"]
                    if changed_during_review:
                        verdict = "inconclusive"
                    # Review suggestions are not user acceptance.
                    record = dict(reviewer_host=host, reviewer_model=model, verdict=verdict,
                                  summary=parsed.get("summary") or text or result["error"],
                                  evidence_sha256=sha, snapshot=digest(evidence["files"]), reviewed_at=now())
                    if changed_during_review:
                        record["summary"] = "复审期间产物已改变，需重新复审。\n" + record["summary"]
                    if result["call_id"]:
                        self.store.ledger.review(result["call_id"], verdict, sha)
                    def finish(r):
                        s = self._stage(r, stage_id)
                        s["review"] = record
                        if s["state"] != "cancelled":
                            s["state"] = "submitted"
                        self._derive(r)
                    self._update(run_id, finish)
                except Exception as exc:
                    def failed(r):
                        s = self._stage(r, stage_id)
                        if s["state"] != "cancelled":
                            s.update(state="submitted", error=f"复审失败：{exc}")
                        self._derive(r)
                    self._update(run_id, failed)
            try:
                launch(review)
            except RuntimeError:
                def restore(r):
                    s = self._stage(r, stage_id)
                    if s["state"] == "reviewing":
                        s["state"] = "submitted"
                        self._derive(r)
                self._update(run_id, restore)
                raise
        return self.store.get_run(run_id)

    def shutdown(self):
        with self._cancel_lock:
            for event in self.cancel_events.values():
                event.set()
            workers = list(self.threads.values())
            watcher = self._cancel_watcher
        for worker in workers:
            worker.join(3)
        if watcher:
            watcher.join(3)


def compress_context(store, data):
    ids = data.get("block_ids") or []
    summary = data.get("summary") or ""
    origin = "manual"
    blocks = [store.archive.expand(bid, task_id=data.get("task_id")) for bid in ids]
    if not summary.strip() and data.get("auto_7b"):
        try:
            with httpx.Client(timeout=20, trust_env=False) as client:
                response = client.post("http://127.0.0.1:11434/api/generate", json=dict(
                    model="ds7b-fast:latest", stream=False, prompt="分层压缩以下上下文，保留目标、决定、约束、证据与待办：\n" +
                    "\n\n".join(b["content"] for b in blocks)))
                response.raise_for_status()
                summary = response.json().get("response", "").strip()
                if not summary:
                    raise ValueError("空摘要")
                origin = "ollama:ds7b-fast:latest"
        except (httpx.HTTPError, ValueError, OSError):
            lines = ["[结构化摘录草稿]"]
            for b in blocks:
                sentences = [s.strip() for s in re.split(r"(?<=[。！？.!?])\s*|\n+", b["content"]) if s.strip()]
                ranked = sorted(enumerate(sentences), key=lambda pair: (
                    not any(w in pair[1] for w in ("目标", "必须", "决定", "约束", "待办", "风险", "TODO")), pair[0]))
                lines.append(f"来源 {b['id']} · tier {b['tier']}")
                lines.extend("- " + s[:500] for _, s in sorted(ranked[:5]))
            summary, origin = "\n".join(lines)[:32768], "extractive_fallback"
    block = store.archive.compress(ids, summary, task_id=data.get("task_id"))
    return dict(block=store.archive.expand(block["id"]), summary_origin=origin)


class TerminalManager:
    def __init__(self, project, bus=None):
        self.project = Path(project)
        self.bus = bus or EventBus()
        self.lock = threading.RLock()
        self.sessions = {}

    def execute(self, session_id, command):
        if not isinstance(command, str) or not command.strip() or len(command) > 65536:
            raise ValueError("终端命令不能为空或超过 64K")
        if not isinstance(session_id, str) or not re.fullmatch(r"[\w-]{1,100}", session_id):
            raise ValueError("终端会话 ID 不合法")
        with self.lock:
            state = self.sessions.setdefault(session_id, dict(cwd=str(self.project), proc=None, thread=None))
            if state.get("thread") and state["thread"].is_alive():
                raise ValueError("此终端仍在执行命令")
            marker = "__WB_CWD_" + uuid.uuid4().hex + "__"
            script = ("$ProgressPreference = 'SilentlyContinue'\n"
                      "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)\n"
                      "$OutputEncoding = [Console]::OutputEncoding\n$global:LASTEXITCODE = 0\n"
                      "$wbExit = 0\ntry {\n" + command +
                      "\nif (-not $?) { $wbExit = 1 }; if ($LASTEXITCODE) { $wbExit = $LASTEXITCODE }\n"
                      "} catch { [Console]::Error.WriteLine($_.ToString()); $wbExit = 1 }\n"
                      f"[Console]::Out.WriteLine('{marker}' + (Get-Location).Path)\nexit $wbExit\n")
            encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
            executable = shutil.which("powershell.exe") or shutil.which("pwsh")
            if not executable:
                raise FileNotFoundError("PowerShell 未安装")
            proc = _spawn([executable, "-NoLogo", "-NoProfile", "-NonInteractive",
                           "-OutputFormat", "Text", "-EncodedCommand", encoded], state["cwd"])
            proc.stdin.close()
            state["proc"] = proc
            starting_cwd = state["cwd"]
            events, readers = _readers(proc)
            def collect():
                ended = set()
                try:
                    while len(ended) < 2:
                        stream, line = events.get()
                        if line is None:
                            ended.add(stream)
                        elif stream == "stdout" and marker in line:
                            before, location = line.split(marker, 1)
                            if before:
                                self._chunk(session_id, state, stream, before)
                            if Path(location.strip()).is_dir():
                                with self.lock:
                                    state["cwd"] = location.strip()
                        else:
                            self._chunk(session_id, state, stream, line)
                    code = proc.wait()
                finally:
                    for reader in readers:
                        reader.join(1)
                self.bus.publish("terminal_exit", dict(session_id=session_id, exit_code=code, cwd=state["cwd"]))
            worker = threading.Thread(target=collect, daemon=True)
            state["thread"] = worker
            self.bus.publish("terminal_started", dict(session_id=session_id, cwd=starting_cwd))
            worker.start()
            return dict(started=True, cwd=starting_cwd)

    def status(self, session_id):
        with self.lock:
            state = self.sessions.get(session_id, {})
            proc = state.get("proc")
            return dict(session_id=session_id, cwd=state.get("cwd", str(self.project)),
                        running=proc is not None and proc.poll() is None)

    def _chunk(self, sid, state, stream, text):
        self.bus.publish("terminal_chunk", dict(session_id=sid, stream=stream, text=text, cwd=state["cwd"]))

    def kill(self, session_id):
        with self.lock:
            state = self.sessions.get(session_id)
            proc = state.get("proc") if state else None
        kill_process_tree(proc)

    def wait(self, session_id, timeout=10):
        state = self.sessions[session_id]
        state["thread"].join(timeout)
        if state["thread"].is_alive():
            raise TimeoutError("终端仍在执行")
        return state

    def shutdown(self):
        for sid in list(self.sessions):
            self.kill(sid)
        for state in list(self.sessions.values()):
            if state.get("thread"):
                state["thread"].join(3)
