"""Native Claude Code / Gemini CLI streams. Match the requested session before accepting text."""
import json
from pathlib import Path
import queue
import shutil
import threading
import time
import uuid


def executable(host, path=None):
    path = path or shutil.which(host + ".exe") or shutil.which(host + ".cmd") or shutil.which(host)
    if not path:
        raise FileNotFoundError(host + " CLI 未安装")
    path = Path(path)
    if path.suffix.lower() not in (".cmd", ".bat"):
        return [str(path)]
    package = path.parent / "node_modules"
    if host == "claude":
        native = package / "@anthropic-ai/claude-code/bin/claude.exe"
        if native.is_file():
            return [str(native)]
        script = package / "@anthropic-ai/claude-code/cli.js"
    else:
        script = package / "@google/gemini-cli/bundle/gemini.js"
    node = shutil.which("node.exe") or shutil.which("node")
    if node and Path(node).suffix.lower() not in (".cmd", ".bat") and script.is_file():
        return [node, str(script)]
    raise FileNotFoundError(host + " CLI 安装入口不可用")


def problem(value):
    # Return categories only; native diagnostic bodies may contain request headers or account details.
    msg = str(value).lower()
    for keys, label in [
        (("no longer supported", "to continue using gemini","to keep using gemini","use antigravity instead"), "当前账号的 Code Assist 线路已停用"),
        (("quota", "rate_limit", "rate limit", "429", "usage limit","out of credits"), "账号额度或速率限制"),
        (("login", "log in", "authenticate", "unauthorized", "authentication", "401", "invalid_grant"), "账号认证失败"),
        (("forbidden", "403", "permission_denied","access denied"), "服务拒绝访问"),
        (("model not found","model_not_found","not_found_error","model is not available"), "所选型号不可用"),
        (("econn", "connection", "timed out","network","fetch failed"), "网络连接失败")]:
        if any(k in msg for k in keys):
            return label
    return ""


class NativeReply:
    def __init__(self, host, session, bind, emit, bound_output=None, on_tool=None):
        self.on_tool = on_tool
        self.bound_output = bound_output
        self.host, self.session, self.bind, self.emit = host, session, bind, emit
        self.confirmed = self.ended = False
        self.partial = False
        self.text = []
        self.usage = {}
        self.model = ""
        self.error = ""

    def visible(self, text):
        if self.bound_output and isinstance(text,str):
            text = self.bound_output.feed(text)
        if isinstance(text,str) and text:
            self.emit("stdout",text)
            self.text.append(text)

    def event(self, event):
        kind = event.get("type")
        if kind == "init" or (kind=="system" and event.get("subtype")=="init"):
            if event.get("session_id") != self.session:
                raise ValueError("宿主初始化了不同的原生会话")
            if not self.confirmed and self.bind:
                self.bind(self.session)
            self.confirmed = True
            self.model = event.get("model") or ""
            return
        if event.get("session_id") and event["session_id"] != self.session:
            raise ValueError("宿主回复属于其他会话")
        if kind=="error":
            self.error = problem(event) or "原生服务返回错误"
        if not self.confirmed:
            return
        if self.on_tool:
            self.on_tool(event)
        from task_policy import active_attempt
        budget = active_attempt()
        if budget is not None:
            budget.observe(self.host, event)
        if self.host=="claude":
            if event.get("parent_tool_use_id"):
                return
            if kind=="stream_event":
                msg=event.get("event") or {}
                if msg.get("type")=="message_start":
                    self.partial=False
                delta=msg.get("delta") or {}
                if delta.get("type")=="text_delta" and delta.get("text"):
                    self.visible(delta["text"])
                    self.partial=True
            elif kind=="assistant":
                msg=event.get("message") or {}
                if event.get("error") or msg.get("model")=="<synthetic>":
                    self.error = problem(event) or "原生服务返回错误"
                elif not self.partial:
                    for block in msg.get("content") or []:
                        if block.get("type")=="text":
                            self.visible(block.get("text"))
            elif kind=="result":
                self.ended = event.get("subtype")=="success" and event.get("is_error") is False
                if not self.ended:
                    self.error=problem(event) or self.error or "Claude Code 本轮失败"
                elif not self.text and not self.error:
                    self.visible(event.get("result"))
                per_model=event.get("modelUsage") or {}
                if len(per_model)==1:
                    self.model=next(iter(per_model))
                native=event.get("usage") or {}
                self.counts(native, "cache_read_input_tokens")
                written = native.get("cache_creation_input_tokens")
                if type(written) is int and written >= 0:
                    self.usage["cache_write_tokens"] = written
        else:
            if kind=="message" and event.get("role")=="assistant":
                self.visible(event.get("content"))
            elif kind=="result":
                self.ended=event.get("status")=="success"
                if not self.ended:
                    self.error=problem(event) or self.error or "Gemini CLI 本轮失败"
                self.counts(event.get("stats") or {}, "cached")

    def counts(self, native, cache):
        for field, key in (("input_tokens","input_tokens"),("output_tokens","output_tokens"),
                           ("cache_read_tokens",cache),("reasoning_tokens","thoughts")):
            n=native.get(key)
            if type(n) is int and n>=0:
                self.usage[field]=n


def run(selection, cwd, prompt, emit, cancel, *, read_only, resume_id, bind, on_dispatch, on_handoff=None, on_tool=None,
        mcp_specs=None):
    from v6_runner import _spawn, _readers, kill_process_tree
    from first_use import proxy_env
    host, model=selection["host"],selection["model"]
    session = str(uuid.UUID(resume_id)) if resume_id else str(uuid.uuid4())
    args=executable(host)
    env=proxy_env()
    bound_output = None
    if host=="claude" and model.startswith("ollama/"):
        model=model.removeprefix("ollama/")
        for name in ("CLAUDE_CODE_OAUTH_TOKEN","ANTHROPIC_CUSTOM_HEADERS","CLAUDE_CODE_USE_BEDROCK","CLAUDE_CODE_USE_VERTEX","CLAUDE_CODE_USE_FOUNDRY"):
            env.pop(name,None)
        env.update(ANTHROPIC_BASE_URL="http://127.0.0.1:11434",ANTHROPIC_AUTH_TOKEN="ollama",ANTHROPIC_API_KEY="ollama",
                   NO_PROXY="127.0.0.1,localhost,::1",no_proxy="127.0.0.1,localhost,::1")
    else:
        from harness_keys import BoundOutput, launch_env
        base = env
        env = launch_env(host, base, expected_scope=selection.get("key_scope"))
        bound_output = BoundOutput(host, base, env)
    if host=="claude":
        args += ["--print","--verbose","--include-partial-messages","--output-format","stream-json","--model",model]
        if read_only:
            args += ["--tools","","--strict-mcp-config"]
        else:
            args += ["--allowedTools", "Edit(/**)"]
        if mcp_specs:
            args += ["--mcp-config", json.dumps({"mcpServers":mcp_specs}, ensure_ascii=False),
                     "--allowedTools", *("mcp__" + name + "__*" for name in mcp_specs)]
    else:
        args += ["--output-format","stream-json","--model",model]
        if read_only:
            args += ["--approval-mode","plan"]
    args += ["--resume" if resume_id else "--session-id",session]
    if host == "gemini":
        import gemini_turn_model
        before = gemini_turn_model.cursor(cwd, session)
    proc=_spawn(args,cwd,env)
    reply=NativeReply(host,session,bind,emit,bound_output,on_tool)
    streams,readers=_readers(proc)
    def write():
        try:
            if host == "gemini":
                proc.stdin.reconfigure(newline="")
            proc.stdin.write(prompt)
            proc.stdin.close()
        except (OSError,ValueError):
            return
        if on_handoff:
            on_handoff()
    try:
        if on_dispatch:
            on_dispatch()
        writer=threading.Thread(target=write,daemon=True)
        writer.start()
        deadline=time.monotonic()+180
        closed=set()
        while len(closed)<2:
            if cancel.is_set() or time.monotonic()>=deadline:
                return dict(ok=False,error="已取消或等待原生回复超时",result_unknown=True,usage=reply.usage)
            try: stream,line=streams.get(timeout=.15)
            except queue.Empty:continue
            if line is None:
                closed.add(stream)
            elif stream=="stderr":
                detail=problem(line)
                if detail:reply.error=detail
            else:
                try:event=json.loads(line)
                except ValueError:continue
                if isinstance(event,dict):reply.event(event)
        if bound_output:
            tail = bound_output.finish()
            if tail:
                emit("stdout", tail)
                reply.text.append(tail)
            reply.model = bound_output.clean(reply.model)
        output = "".join(reply.text)
        ok = proc.wait(timeout=4) == 0 and reply.confirmed and reply.ended and bool(output.strip())
        actual, source = reply.model, "native_stream"
        if host == "gemini":
            actual = gemini_turn_model.actual_model(cwd, session, before, output, resumed=bool(resume_id)) if ok else ""
            if bound_output:
                actual = bound_output.clean(actual)
            source = "native_session" if actual else "request_only"
        return dict(ok=ok, output=output if ok else "", usage=reply.usage, requested_model=selection["model"],
                    actual_model=actual, model_source=source,
                    error="" if ok else reply.error or "未收到宿主的成功回执",
                    unavailable=(reply.error or "") if not ok and not reply.ended else "",
                    result_unknown=not ok and not reply.error)
    finally:
        kill_process_tree(proc)
        for thread in readers:
            thread.join(1)

