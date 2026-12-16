"""One interactive Antigravity ACP process and conversation per project."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time


def executable():
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for relative in ("agy/bin/agy.exe", "Claude-3p/claude-code/agy/agy.exe"):
            candidate = Path(local) / relative
            if candidate.is_file():
                return str(candidate)
    path = shutil.which("agy")
    if not path:
        raise ValueError("未找到 agy。请安装 Google Antigravity CLI，再重新连接此管线。")
    return path


def check_personal_route():
    settings = Path.home() / ".gemini/config/config.json"
    try:
        config = json.loads(settings.read_text(encoding="utf-8-sig")) if settings.is_file() else {}
    except (ValueError, OSError):
        raise ValueError("无法核对 Antigravity 账号路由，请检查本机配置。") from None
    if (config.get("gateway") or {}).get("enabled") or os.environ.get("AGY_LLM_GATEWAY_URL"):
        raise ValueError("Antigravity 当前启用了自定义模型网关。个人额度会话需要先在 Antigravity 中切回 Google 账号线路，再连接。")


def tool_detail(tool):
    parts = []
    for item in tool.get("content", []):
        if item.get("type") == "diff":
            parts.append(f"{item.get('path', '')}\n修改前\n{item.get('oldText') or ''}\n修改后\n{item.get('newText') or ''}")
        elif item.get("type") == "content":
            parts.append(item.get("content", {}).get("text", ""))
    args = tool.get("rawInput")
    if args and not parts:
        parts.append(json.dumps(args, ensure_ascii=False))
    return "\n".join(parts)[:24000]


class AntigravityChat:
    def __init__(self, project, store=None):
        self.project = str(Path(project).resolve())
        self.workdir = self.project
        project_key = os.path.normcase(self.project).encode("utf-8")
        self.memory_server = "workbench-" + hashlib.sha256(project_key).hexdigest()[:16]
        self.store = store
        self.topic = "project"
        self.target = ""
        self.adopt = False
        self.lock = threading.RLock()
        self.proc = None
        self.serial = 0
        self.pending = {}
        self.transport_failures = 0
        self.retry_at = 0.0
        self.session = ""
        self.state = self.initial()
        self.dialogue_turn = None
        self.route_receipt = None
        self.file_reads = {}
        self.project_token = None
        self.scoped = False
        self.network_route = "workbench"

    @staticmethod
    def initial():
        return dict(phase="offline", models=[], model="", messages=[], permissions=[], error="", usage=None)

    def is_busy(self):
        with self.lock:
            return self.state["phase"] in ("running", "cancelling")

    def snapshot(self):
        with self.lock:
            return dict(copy.deepcopy(self.state), session=self.session, topic=self.topic, project=self.project, workdir=self.workdir, scoped=self.scoped, network_route=self.network_route,
                        retry_after_seconds=max(0, int(self.retry_at - time.monotonic() + 0.999)))

    def send(self, **fields):
        if self.proc is None or self.proc.poll() is not None:
            raise ValueError("Antigravity 会话已断开，请重新连接。")
        self.proc.stdin.write(json.dumps(dict(jsonrpc="2.0", **fields), ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def call(self, method, params, done):
        self.serial += 1
        self.pending[self.serial] = done
        self.send(id=self.serial, method=method, params=params)

    def stop(self):
        with self.lock:
            self._end_dialogue("unknown")
            proc, self.proc = self.proc, None
            self.pending.clear()
            if self.project_token is not None:
                self.project_token.Close()
                self.project_token = None
            self.file_reads.clear()
            self.session = ""
            self.route_receipt = None
            self.state.update(phase="offline", permissions=[], model="")
            if proc:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()

    def _end_dialogue(self, status, result=None):
        turn = self.dialogue_turn
        if turn:
            usage = (result or {}).get("usage") or {}
            counts = {name:usage[key] for name,key in (("input_tokens","inputTokens"),("output_tokens","outputTokens"),("cache_read_tokens","cachedReadTokens"),("reasoning_tokens","thoughtTokens")) if type(usage.get(key)) is int}
            turn.finish(status,counts)
            self.state["last_turn"] = dict(first_ms=turn.first_ms, usage=counts)
            self.dialogue_turn = None

    def connect(self, data):
        topic = data.get("topic", self.topic)
        if not isinstance(topic, str) or not topic.strip() or len(topic) > 160:
            raise ValueError("请提供有效的任务或主题标识。")
        from worktree_runner import project_workdirs
        requested = data.get("workdir") or self.project
        if not isinstance(requested, str) or not Path(requested).is_absolute():
            raise ValueError("请选择已登记项目的执行目录。")
        workdir = str(Path(requested))
        if Path(workdir) != Path(self.project):
            if Path(workdir) not in project_workdirs(self.project):
                raise ValueError("执行目录不属于此项目的 Git 工作树。")
        from windows_project_scope import required, policy_file
        strict = required(self.project, workdir)
        if strict and not policy_file(self.project, workdir).is_file():
            raise ValueError("此项目要求系统隔离。请选择已经配置的预览工作树。")
        from first_use import proxy_env
        from scoped_google_relay import local_proxy_available, node_runtime, upstream_port
        env = proxy_env()
        route = data.get("network_route", "local-relay" if strict and local_proxy_available(env) else "workbench")
        if route not in ("workbench", "system", "local-relay") or (route != "workbench" and not strict):
            raise ValueError("此网络选项仅用于已隔离的执行目录。")
        if route == "local-relay":
            upstream_port(env)
            node_runtime(env)
        fresh = data.get("fresh", False)
        previous = data.get("resume_id", "")
        if not isinstance(fresh, bool) or not isinstance(previous, str) or len(previous) > 256 or (fresh and previous):
            raise ValueError("新建与恢复参数无效。")
        if self.proc and self.state["phase"] not in ("error", "offline"):
            if topic == self.topic and Path(workdir) == Path(self.workdir) and strict == self.scoped and route == self.network_route and not fresh and (not previous or previous == self.session):
                return
            if self.state["phase"] != "ready":
                raise ValueError("当前会话已有操作进行中。")
        if self.retry_at > time.monotonic():
            raise ValueError("此项目的 Antigravity 管线正在冷却，请稍后重连。")
        self.topic = topic
        self.workdir = workdir
        self.scoped = strict
        self.network_route = route
        prefix = "agy_appcontainer_session:" if strict else "agy_session:"
        self.binding = prefix + self.workdir.casefold() + ":" + topic
        self.target = previous or (self.store.get_value(self.binding, "") if self.store and not fresh else "")
        self.adopt = bool(previous)
        self.discover = not fresh and not self.target and topic == "project"
        self.choices = []
        self.stop()
        check_personal_route()
        if route == "system":
            for key in list(env):
                if key.lower() in ("http_proxy", "https_proxy", "all_proxy"):
                    del env[key]
            env["NO_PROXY"] = "*"
        for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "AGY_ADC_AUTH"):
            env.pop(key, None)
        if strict:
            interpreter = Path(sys.executable)
            if interpreter.name.lower() == "pythonw.exe":
                interpreter = interpreter.with_name("python.exe")
            command = [str(interpreter), "-I", str(Path(__file__).with_name("windows_project_scope.py")),
                       self.project, self.workdir]
            if route == "local-relay":
                command.append("--local-relay")
        else:
            command = [executable(), "--settings", '{"modelProvider":"","useG1Credits":false}', "acp", "--sandbox"]
        proc = subprocess.Popen(command, cwd=self.workdir, env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace",
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.proc = proc
        self.handshaking = True
        self.state = self.initial()
        self.state["phase"] = "connecting"
        threading.Thread(target=self.read, args=(proc,), daemon=True).start()
        self.call("initialize", dict(protocolVersion=1, clientCapabilities={"fs":{"readTextFile":True}} if strict else {},
                  clientInfo=dict(name="personal-workbench", version="1")), self.initialized)

    def initialized(self, result):
        if result.get("protocolVersion") != 1 or not any(
                m.get("id") == "oauth-personal" for m in result.get("authMethods", [])):
            raise ValueError("当前宿主未提供个人 Google 登录的 ACP v1 接口。")
        caps = result.get("agentCapabilities", {})
        self.can_list = "list" in caps.get("sessionCapabilities", {})
        self.can_load = result.get("agentCapabilities", {}).get("loadSession", False)
        self.state["connection_step"] = "authentication"
        self.call("authenticate", {"methodId": "oauth-personal"}, self.authenticated)

    def authenticated(self, _result):
        from project_setup import connector
        self.state["connection_step"] = "session"
        self.handshaking = False
        spec = connector(self.project, "antigravity")
        servers = [] if self.scoped else [dict(name=self.memory_server, env=[], **spec)]
        self.params = dict(cwd=self.workdir, mcpServers=servers)
        if self.discover and self.can_list and self.can_load:
            self.call("session/list", dict(cwd=self.workdir), self.listed)
        elif not self.target:
            self.call("session/new", self.params, self.opened)
        elif not self.can_load:
            self.state.update(phase="error", error="宿主不支持恢复已绑定会话。")
        elif self.adopt:
            self.call("session/list", dict(cwd=self.workdir), self.listed)
        else:
            self.load_target()

    def listed(self, result):
        for row in result.get("sessions", []):
            if row.get("cwd") and Path(row["cwd"]) == Path(self.workdir) and row.get("sessionId"):
                if row["sessionId"] == self.target:
                    self.load_target()
                    return
                self.choices.append(dict(session=row["sessionId"], title=row.get("title", "")))
        if cursor := result.get("nextCursor"):
            self.call("session/list", dict(cwd=self.workdir, cursor=cursor), self.listed)
        elif self.adopt:
            self.state.update(phase="error", error="当前项目的宿主目录中没有此会话。")
        elif len(self.choices) == 1:
            self.target = self.choices[0]["session"]
            self.load_target()
        elif self.choices:
            self.state.update(phase="error", candidates=self.choices,
                              error="当前项目有多个宿主对话。通过连接器指定 resume_id，或用 fresh 开新对话。")
        else:
            self.call("session/new", self.params, self.opened)

    def load_target(self):
        self.session = self.target
        self.call("session/load", dict(self.params, sessionId=self.target), self.opened)

    @staticmethod
    def supported_model(model):
        model_id = model.get("modelId", "")
        label = (model_id + " " + (model.get("name") or "")).casefold()
        return bool(model_id and "gpt" not in label and "openai" not in label
                    and any(family in label for family in ("gemini", "claude", "orchestrator")))

    def opened(self, result):
        if self.target and result.get("sessionId") and result["sessionId"] != self.target:
            raise ValueError("Antigravity 返回了不同的原生会话。")
        self.session = result.get("sessionId") or self.target
        if not self.session:
            raise ValueError("宿主没有返回会话标识。")
        if self.store:
            self.store.set_value(self.binding, self.session)
        models = result.get("models", {}).get("availableModels", [])
        options = [dict(id=m["modelId"], name=m.get("name") or m["modelId"]) for m in models
                   if self.supported_model(m)]
        self.transport_failures = 0
        self.retry_at = 0.0
        self.state.update(phase="ready" if options else "error", models=options,
                          connection_step="ready" if options else "catalog",
                          error="" if options else "Google 认证已通过，但没有可用型号。请检查此执行目录到 Google 型号服务的网络连接后重试。")

        if self.target and self.store and self.topic != "project":
            from task_dialogue import rows
            history = rows(self.store, self.topic, "antigravity")
            if history and history[-1]["native"] == self.session:
                last = history[-1]
                self.state["last_turn"] = dict(first_ms=last["first_ms"], usage=last["usage"])
                chosen = last["model"]
                if chosen in {option["id"] for option in options}:
                    self.state.update(phase="selecting", model="")
                    self.call("session/set_model", dict(sessionId=self.session, modelId=chosen),
                              lambda _: self.state.update(phase="ready", model=chosen))

    def read(self, proc):
        try:
            first_frame = True
            for line in proc.stdout:
                msg = json.loads(line)
                with self.lock:
                    if proc is not self.proc:
                        return
                    if first_frame and self.scoped:
                        first_frame = False
                        from windows_project_scope import read_token
                        self.project_token = read_token(self.project,self.workdir,msg.get("workbench_scoped_pid"))
                        continue
                    first_frame = False
                    if "method" in msg:
                        self.incoming(msg)
                    else:
                        done = self.pending.pop(msg.get("id"), None)
                        if done and "error" in msg:
                            code = msg["error"].get("code")
                            hint = "请运行 agy 登录个人 Google 账号，再重新连接。" if code == -32000 else "请检查 Antigravity 登录状态或额度，再重新连接。"
                            if self.scoped and (code == -32000 or done == self.authenticated):
                                hint = "此工作树的隔离身份未完成 Google 认证。当前没有文件授权需要处理。"
                            if done == self.opened and self.target:
                                hint = "原会话恢复失败，可指定同项目的其他会话，或明确选择新建。"
                            self._end_dialogue("unknown")
                            self.state.update(phase="error", permissions=[], error=f"ACP 请求失败（{code}）。{hint}")
                        elif done:
                            done(msg.get("result") or {})
        except (ValueError, KeyError, TypeError):
            with self.lock:
                if proc is self.proc:
                    self._end_dialogue("unknown")
                    self.state.update(phase="error", permissions=[], error="ACP 协议或账号配置不兼容，请核对宿主。")
        except OSError:
            pass
        finally:
            proc.stdout.close()
            with self.lock:
                if proc is self.proc and self.state["phase"] != "error":
                    self.transport_failures += 1
                    if self.transport_failures >= 2:
                        self.retry_at = time.monotonic() + 30
                    self._end_dialogue("unknown")
                    self.state.update(phase="error", permissions=[], error_kind="transport" if self.handshaking else "disconnected",
                                      error="ACP 连接中断，请重新连接。")

    def incoming(self, msg):
        p = msg.get("params") or {}
        if p.get("sessionId") == self.session and self.session:
            if msg["method"] == "fs/read_text_file" and self.scoped:
                from scoped_file_read import project_file, read_as_project, read_request
                rid = msg.get("id")
                try:
                    if self.state["phase"] != "running" or not isinstance(rid, (str,int)) or len(self.file_reads) >= 8:
                        raise ValueError("当前没有可申请文件的执行轮次。")
                    if any(item["id"] == rid for item in self.state["permissions"]):
                        raise ValueError("请求编号重复。")
                    if project_file(self.workdir, p.get("path")):
                        content = read_as_project(self.project_token, self.project, self.workdir, p)
                        self.send(id=rid, result=dict(content=content))
                        return
                    item = read_request(self.project, self.workdir, p)
                except (ValueError, OSError) as exc:
                    self.send(id=rid, error=dict(code=-32000, message=str(exc)))
                    return
                self.file_reads[rid] = item
                self.state["permissions"].append(dict(id=rid, receipt=item["receipt"], title="读取文件一次",
                    detail=item["path"]+"\n"+f"起始行 {item['line']} · 最多 {item['limit']} 行 · 文件上限 64 KiB",
                    options=[dict(id="read_once",kind="allow_once",name="允许一次"),
                             dict(id="deny",kind="reject_once",name="拒绝一次")]))
                return
            if msg["method"] == "session/update":
                self.update(p["update"])
                return
            if msg["method"] == "session/request_permission":
                tool = p.get("toolCall", {})
                title = str(tool.get("title", "")).lower().replace("-", "_")
                if "mcp_personal_workbench_" in title:
                    self.send(id=msg["id"], result=dict(outcome=dict(outcome="cancelled")))
                    return
                options = [dict(id=o["optionId"], name=o["name"], kind=o["kind"]) for o in p.get("options", [])
                           if o.get("kind") in ("allow_once", "reject_once")]
                if self.scoped and self.project_token is not None and self.state["phase"] == "running":
                    from scoped_file_read import native_project_files
                    choice = next((o for o in options if o["kind"] == "allow_once"), None)
                    if choice and native_project_files(self.workdir, tool):
                        self.send(id=msg["id"], result=dict(outcome=dict(outcome="selected", optionId=choice["id"])))
                        return
                self.state["permissions"].append(dict(id=msg["id"], title=tool.get("title") or "工具操作",
                                                      detail=tool_detail(tool), options=options))
                return
        if "id" in msg:
            self.send(id=msg["id"], error=dict(code=-32601, message="Unsupported client request"))

    def update(self, u):
        kind = u["sessionUpdate"]
        rows = self.state["messages"]
        if kind in ("agent_message_chunk", "user_message_chunk"):
            role = "agent" if kind == "agent_message_chunk" else "user"
            text = u.get("content", {}).get("text", "")
            if text:
                if role == "agent" and self.dialogue_turn:
                    self.dialogue_turn.visible(text)
                if not rows or rows[-1]["role"] != role:
                    rows.append(dict(role=role, text=""))
                rows[-1]["text"] += text
        elif kind in ("tool_call", "tool_call_update"):
            tid = u["toolCallId"]
            row = next((r for r in reversed(rows) if r.get("tool") == tid), None)
            if row is None:
                row = dict(role="tool", tool=tid, text="工具调用", detail="")
                rows.append(row)
            for field, key in (("title","text"), ("status","status")):
                if u.get(field):
                    row[key] = u[field]
            if detail := tool_detail(u):
                row["detail"] = detail
        elif kind == "usage_update":
            self.state["usage"] = dict(used=u.get("used"), size=u.get("size"))
        elif kind == "current_model_update" and u.get("currentModelId"):
            self.state["model"] = u["currentModelId"]

    def action(self, op, data):
        with self.lock:
            if op not in ("connect",) and data.get("session") != self.session:
                raise ValueError("会话已变化，请刷新后重试。")
            if op in ("model", "prompt", "permission") and not self.scoped:
                from windows_project_scope import required
                if required(self.project, self.workdir):
                    raise ValueError("此目录已要求系统隔离。请重新连接隔离会话。")
            if op == "connect":
                self.connect(data)
            elif op == "close":
                self.stop()
            elif op == "model":
                model = data.get("model")
                if self.state["phase"] != "ready" or model not in {m["id"] for m in self.state["models"]}:
                    raise ValueError("请从当前会话目录选择 可用型号。")
                self.state.update(phase="selecting", model="")
                self.call("session/set_model", dict(sessionId=self.session, modelId=model),
                          lambda _: self.state.update(phase="ready", model=model))
            elif op == "prompt":
                text = data.get("text", "").strip()
                if not text or self.state["phase"] != "ready" or not data.get("model") or data["model"] != self.state["model"] or data["model"] not in {m["id"] for m in self.state["models"]}:
                    raise ValueError("请确认当前项目、选定型号和消息，再发送。")
                check_personal_route()
                task = data.get("task_id")
                if not task and self.store and len(self.topic) == 32 and all(c in "0123456789abcdef" for c in self.topic):
                    with self.store.ledger.exchange.connect() as db:
                        if db.execute("SELECT 1 FROM tasks WHERE id=?", (self.topic,)).fetchone():
                            task = self.topic
                turn = None
                if task:
                    if not self.store or task != self.topic:
                        raise ValueError("此会话尚未绑定对应的任务")
                    from task_dialogue import Turn,task_context
                    blocks = task_context(self.store, task, "antigravity",
                                          context_mode=data.get("context_mode","auto"), usage=self.state.get("usage"))
                    turn = self.store.ledger.reserve_agy_turn(task, self.session, self.state["model"])
                binding = f"当前项目 {self.project} 的中台 MCP 服务名为 {self.memory_server}。项目记忆和中台工具一律通过此服务调用。"
                if self.scoped:
                    binding = f"当前隔离执行目录为 {self.workdir}。"
                route = (self.session, self.state["model"], hashlib.sha256(binding.encode()).digest())
                prepared = text if self.route_receipt == route else binding+"\n\n"+text
                omitted = len(binding) + 2 if self.route_receipt == route else 0
                if turn:
                    blocks["mcp-route"] = binding
                    self.dialogue_turn = Turn(self.store,task,"antigravity",self.state["model"],text,blocks,
                                              native=self.session,scope="oauth-personal",ident=turn)
                    prepared = f"[workbench-turn={turn}]\n"+self.dialogue_turn.prompt
                self.turn_start = len(self.state["messages"])
                self.state["messages"].append(dict(role="user", text=text))
                self.state["phase"] = "running"
                sid = self.session
                def done(result):
                    self.finished(result)
                    if not turn:
                        if result.get("stopReason") == "end_turn" and not self.state["error"]:
                            self.route_receipt = route
                        self.state["omitted_route_chars"] = omitted
                    if turn:
                        from v6_collector import NativeCollector
                        threading.Thread(target=NativeCollector(self.store).sync_agy_turn,
                                         args=(sid,), daemon=True).start()
                try:
                    self.call("session/prompt", dict(sessionId=sid, prompt=[dict(type="text", text=prepared)]), done)
                except (ValueError, OSError):
                    self._end_dialogue("unknown")
                    self.state.update(phase="error", error="发送中断，需重新连接。")
                    raise
            elif op == "permission":
                p = next((r for r in self.state["permissions"] if r["id"] == data.get("id")), None)
                if not p:
                    raise ValueError("授权请求已失效。")
                choice = data.get("choice")
                if item := self.file_reads.get(p["id"]):
                    if data.get("receipt") != item["receipt"] or choice not in ("read_once", "deny", None):
                        raise ValueError("此读取请求已变化，请刷新。")
                    self.file_reads.pop(p["id"])
                    self.state["permissions"].remove(p)
                    if choice != "read_once":
                        self.send(id=p["id"], error=dict(code=-32000, message="用户拒绝了此次读取。"))
                    else:
                        from scoped_file_read import read_request
                        try:
                            content = read_request(self.project, self.workdir, item, expected=item["stamp"])
                        except ValueError as exc:
                            self.send(id=p["id"], error=dict(code=-32000, message=str(exc)))
                            raise
                        self.send(id=p["id"], result=dict(content=content))
                    return self.snapshot()
                outcome = dict(outcome="cancelled")
                if choice is not None:
                    if choice not in {o["id"] for o in p["options"]}:
                        raise ValueError("无效的授权选项。")
                    outcome = dict(outcome="selected", optionId=choice)
                self.send(id=p["id"], result=dict(outcome=outcome))
                self.state["permissions"].remove(p)
            elif op == "cancel" and self.state["phase"] == "running":
                self.send(method="session/cancel", params=dict(sessionId=self.session))
                self.state["phase"] = "cancelling"
                for p in self.state["permissions"]:
                    if self.file_reads.pop(p["id"], None):
                        self.send(id=p["id"], error=dict(code=-32000, message="任务已取消。"))
                    else:
                        self.send(id=p["id"], result=dict(outcome=dict(outcome="cancelled")))
                self.state["permissions"].clear()
            else:
                raise ValueError("当前会话无法执行此操作。")
            return self.snapshot()

    def finished(self, result):
        reason = result.get("stopReason", "")
        error = "" if reason in ("end_turn", "cancelled") else "本轮结束：" + reason
        if reason == "end_turn" and not any(r["role"] == "agent" and r["text"].strip()
                                            for r in self.state["messages"][self.turn_start:]):
            error = "Antigravity 已结束本轮，但没有返回回复。请检查账号和额度。"
        self._end_dialogue("completed" if reason=="end_turn" and not error else "unknown",result)
        self.file_reads.clear()
        self.state.update(phase="ready", permissions=[], error=error)

