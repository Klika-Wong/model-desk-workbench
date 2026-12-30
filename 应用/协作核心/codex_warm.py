"""One bounded, private stdio worker for read-only Codex project conversations.

Never replay turn/start. An idle miss uses normal exec resume on the native id.
"""
import atexit
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import threading
import time
import uuid

from codex_retry import CatalogRejection, catalog_error, diagnostic, rejected

_lock = threading.Lock()
_idle = None
_busy = False
IDLE_SECONDS = 45
_FIELDS = dict(inputTokens="input_tokens", outputTokens="output_tokens",
               cachedInputTokens="cache_read_tokens", reasoningOutputTokens="reasoning_tokens",
               cacheWriteInputTokens="cache_write_tokens")
_TOOLS = dict(commandExecution="command_execution", fileChange="file_change",
              mcpToolCall="mcp_tool_call", webSearch="web_search")


def _read_hint(page, server, prompt):
    """Only describe a single, explicitly named, simple reader. Never copy MCP prose."""
    prompt = prompt.partition("\n\n[工作台上下文变化]")[0]
    items = page.get("data")
    if not isinstance(items, list) or page.get("nextCursor"):
        return ""
    rows = [s for s in items if isinstance(s, dict) and s.get("name") == server]
    if len(rows) != 1 or rows[0].get("toolsError"):
        return ""
    tools = rows[0].get("tools")
    if not isinstance(tools, dict) or len(tools) != 1:
        return ""
    name, tool = next(iter(tools.items()))
    if not isinstance(tool, dict) or tool.get("name") != name:
        return ""
    for word in (server, name):
        if (not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,39}", word) or "__" in word
                or not re.search(r"(?<![\w.])"+re.escape(word)+r"(?![\w.])", prompt, re.ASCII)):
            return ""
    schema = tool.get("inputSchema") or {}
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
        return ""
    props = schema["properties"]
    if (schema.get("type") != "object" or len(props) != 1
            or schema.get("required") != list(props)
            or set(schema) - {"properties","required","title","type","additionalProperties"}):
        return ""
    arg, rule = next(iter(props.items()))
    if (not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,31}", arg)
            or not isinstance(rule, dict) or set(rule) - {"title","type"}
            or rule.get("type") != "string"
            or not re.search(r"(?<!\w)"+arg+r"(?!\w)",prompt,re.ASCII)):
        return ""
    entry = f"tools.mcp__{server}__{name}"
    if os.environ.get("WORKBENCH_CODEX_MCP_COMPACT", "0") == "1":
        # A schema hint only. Do not discard content or change any tool response.
        out = tool.get("outputSchema")
        if (isinstance(out, dict) and out.get("type") == "object"
                and not set(out) - {"properties","required","type","title","additionalProperties"}
                and out.get("required") == ["result"] and isinstance(out.get("properties"), dict)
                and list(out["properties"]) == ["result"]
                and isinstance(out["properties"]["result"], dict)
                and out["properties"]["result"].get("type") == "string"):
            return f"只读 {entry}({{{arg}:string}}) 成功值在 structuredContent.result。\n"
    return (f"可用只读工具，按需直接调用并读取内容，参数按用户要求填写。"
            f"示例 text((await {entry}({{{arg}:值}})).content)\n")


class Worker:
    def __init__(self, key, command, cwd, env):
        import v6_runner as vr
        self.key = key
        self.ident = ""
        self.total = None
        self.timer = None
        self.log = None
        self.stamp = None
        self.serial = 0
        self.startup = {}
        self.proc = vr._spawn(command, cwd, env)
        try:
            self.events, self.readers = vr._readers(self.proc)
        except BaseException:
            vr.kill_process_tree(self.proc)
            raise

    def close(self):
        from v6_runner import kill_process_tree
        if self.timer:
            self.timer.cancel()
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        kill_process_tree(self.proc)
        for r in self.readers:
            r.join(1)

    def write(self, payload):
        self.proc.stdin.write(json.dumps(payload,ensure_ascii=False)+"\n")
        self.proc.stdin.flush()

    def receive(self):
        while True:
            self.check()
            try:
                channel,line=self.events.get(timeout=.1)
            except queue.Empty:
                if self.proc.poll() is not None:
                    raise RuntimeError("Codex 会话进程已结束")
                continue
            if line is None:
                raise RuntimeError("Codex 会话管道已关闭")
            if channel=="stderr":
                continue
            event=json.loads(line)
            if event.get("method") == "mcpServer/startupStatus/updated":
                detail = event["params"]
                self.startup[detail["name"]] = detail["status"]
            if "method" in event and "id" in event:
                # No interactive grants or client-provided tools on this transport.
                self.write(dict(id=event["id"],error=dict(code=-32601,message="Unsupported request")))
                raise RuntimeError("Codex 请求了当前只读会话不支持的交互")
            return event

    def check(self):
        if self.cancel.is_set():
            raise InterruptedError("用户取消运行")
        if time.monotonic()>=self.deadline:
            raise TimeoutError("Codex 原生会话等待超时")

    def rpc(self,method,params):
        self.check()
        self.serial+=1
        self.write(dict(id=self.serial,method=method,params=params))
        while True:
            e=self.receive()
            if e.get("id")==self.serial:
                if "error" in e:
                    if method in ("thread/start", "turn/start") and catalog_error(e["error"]):
                        raise CatalogRejection
                    raise RuntimeError("Codex 未确认 "+method)
                return e["result"]
            if e.get("method") in ("turn/started","turn/completed","error"):
                raise RuntimeError("Codex 原生会话状态不一致")

    def initialize(self, cwd, model, effort):
        self.rpc("initialize",dict(clientInfo=dict(name="personal_workbench",version="1.0")))
        self.write(dict(method="initialized",params={}))
        r=self.rpc("thread/start",dict(model=model,cwd=str(cwd),sandbox="read-only",approvalPolicy="never"))
        if (r["model"]!=model or r.get("reasoningEffort")!=effort or r["approvalPolicy"]!="never"
                or r["sandbox"]["type"]!="readOnly" or r["sandbox"].get("networkAccess")
                or Path(r["cwd"]).resolve()!=Path(cwd).resolve()):
            raise RuntimeError("Codex 会话配置与请求不一致")
        path=r["thread"].get("path")
        if path:
            self.log=Path(path)
        self.ident=r["thread"]["id"]
        if str(uuid.UUID(self.ident))!=self.ident:
            raise ValueError("无效原生会话")

    def ready(self, servers):
        while servers:
            if any(self.startup.get(s) in ("failed","cancelled") for s in servers):
                raise RuntimeError("MCP 服务未就绪，未派发")
            if all(self.startup.get(s) == "ready" for s in servers):
                return
            self.receive()

    def run(self,prompt,model,effort,emit,tool,handoff):
        tid=self.rpc("turn/start",dict(threadId=self.ident,model=model,effort=effort,
                    input=[dict(type="text",text=prompt,text_elements=[])]))["turn"]["id"]
        if handoff:
            handoff()
        from codex_retry import RetryGuard, STALL
        guard=RetryGuard()
        stalled=False
        answer=[]
        total=None
        while True:
            event=self.receive()
            name=event.get("method")
            p=event.get("params") or {}
            if p.get("threadId",self.ident)!=self.ident:
                raise RuntimeError("Codex 线程不匹配")
            if name == "error" and p.get("turnId") == tid and catalog_error(p.get("error")):
                raise CatalogRejection
            if guard.app_event(name, p, tid):
                stalled=True
                break
            if name in ("turn/started","turn/completed"):
                if p["turn"]["id"]!=tid:
                    raise RuntimeError("Codex 轮次不匹配")
                if name=="turn/completed":
                    if catalog_error(p["turn"].get("error")):
                        raise CatalogRejection
                    if p["turn"]["status"]!="completed" or p["turn"].get("error"):
                        raise RuntimeError("Codex 未正常完成")
                    break
            elif name=="error" and not p.get("willRetry"):
                raise RuntimeError("Codex 会话执行异常")
            elif name in ("thread/tokenUsage/updated","item/started","item/completed"):
                if p.get("turnId")!=tid:
                    raise RuntimeError("Codex 事件轮次不匹配")
                if name=="thread/tokenUsage/updated":
                    total={v:p["tokenUsage"]["total"].get(k) for k,v in _FIELDS.items()}
                    continue
                item=p["item"]
                kind=item["type"]
                if kind=="agentMessage" and name=="item/completed":
                    if item.get("phase") == "commentary":
                        emit("progress", item["text"])
                        continue
                    text=item["text"]
                    answer.append(text)
                    emit("stdout",text)
                elif kind in _TOOLS:
                    normalized=dict(item,type=_TOOLS[kind])
                    if tool:
                        tool(dict(type=name.replace("/","."),item=normalized))
                    emit("tool",json.dumps(normalized,ensure_ascii=False)+"\n")
        if self.cancel.is_set():
            raise InterruptedError("用户取消运行")
        if stalled:
            from v6_runner import codex_turn_usage
            counters=total or dict.fromkeys(_FIELDS.values())
            usage=codex_turn_usage(counters,self.total) if self.total else counters
            self.total=None  # Never return a disconnected worker to the idle slot.
            return dict(ok=False,output="".join(answer),usage=usage,cancelled=False,
                        stderr="",error=STALL,result_unknown=True,retry_stalled=True)
        if self.proc.poll() not in (None, 0):
            raise RuntimeError("Codex 会话异常退出")
        if not answer or not "".join(answer).strip():
            raise RuntimeError("Codex 缺少有效回答")
        from v6_runner import codex_turn_usage
        counters=total or dict.fromkeys(_FIELDS.values())
        usage=codex_turn_usage(counters,self.total) if self.total else counters
        self.total=total
        self.stamp=_stamp(self.log) if self.log else None
        return dict(ok=True,output="".join(answer),usage=usage,cancelled=False,stderr="",error="",
                    cli_status=dict(diagnostic(model), invocation="succeeded"))


def _stamp(path):
    try:
        stat=path.stat()
        return stat.st_mtime_ns,stat.st_size,stat.st_ino
    except OSError:
        return None


def _scope(cwd,cmd,env,model):
    project=Path(cwd).resolve()
    home=Path(env.get("CODEX_HOME") or Path.home()/".codex")
    files=[home/"config.toml",home/"auth.json",home/"AGENTS.md",home/"AGENTS.override.md",Path(cmd[0])]
    for directory in (project,*project.parents):
        files.extend((directory/"AGENTS.md",directory/"AGENTS.override.md",directory/".codex/config.toml"))
    state=[_stamp(f) for f in files]
    return hashlib.sha256(json.dumps([str(project),cmd,env,model,state],sort_keys=True).encode()).digest()


def shutdown(expected=None):
    global _idle
    with _lock:
        if _idle is None or (expected is not None and _idle is not expected):
            return
        worker,_idle=_idle,None
    worker.close()


atexit.register(shutdown)


def chat(exe,cwd,env,config,model,effort,resume,prompt,emit,cancel,bind,dispatch,tool,handoff,servers=()):
    """None means no prompt was submitted, and standard CLI is safe."""
    global _idle,_busy
    from v6_runner import codex_usage_before_resume
    cmd=[exe,"app-server","--listen","stdio://","-c",config,"-c",f'model_reasoning_effort="{effort}"']
    key=_scope(cwd,cmd,env,model)
    if cancel.is_set():
        raise InterruptedError("用户取消运行")
    with _lock:
        if _busy or (resume and (not _idle or resume!=_idle.ident)):
            return None
        _busy=True
        worker,_idle=_idle,None
    try:
        if worker:
            worker.timer.cancel()
        if resume:
            native=codex_usage_before_resume(resume)
            if (worker.key!=key or worker.proc.poll() is not None or not worker.total or not native
                    or (worker.log and (not worker.stamp or worker.stamp!=_stamp(worker.log)))
                    or any(native.get(k)!=worker.total.get(k) for k in ("input_tokens","output_tokens","cache_read_tokens"))):
                return None
        else:
            if worker:
                worker.close()
                worker=None
            try:
                worker=Worker(key,cmd,cwd,env)
            except OSError:
                return None
        worker.cancel=cancel
        worker.deadline=time.monotonic()+1800
        if not resume:
            worker.deadline=time.monotonic()+(30 if servers else 15)
            try:
                worker.initialize(cwd,model,effort)
                worker.ready(servers)
                if (len(servers) == 1 and os.environ.get("WORKBENCH_CODEX_MCP_HINT", "0") == "1"
                        and servers[0] in prompt.partition("\n\n[工作台上下文变化]")[0]):
                    page = worker.rpc("mcpServerStatus/list", dict(threadId=worker.ident, limit=32))
                    if isinstance(page, dict):
                        prompt = _read_hint(page, servers[0], prompt) + prompt
            except CatalogRejection:
                return rejected(model)
            except InterruptedError:
                raise
            except (OSError,RuntimeError,KeyError,TypeError,ValueError):
                if cancel.is_set():
                    raise InterruptedError("用户取消运行")
                if servers:
                    raise RuntimeError("只读 MCP 初始化未确认，未派发") from None
                # The worker has received no user prompt. Use the original CLI.
                return None
            worker.deadline=time.monotonic()+1800
        worker.check()
        if resume and any(worker.startup.get(s) != "ready" for s in servers):
            raise RuntimeError("MCP 服务状态已变化，未派发")
        bind(worker.ident)
        worker.check()
        dispatch()
        try:
            result=worker.run(prompt,model,effort,emit,tool,handoff)
        except CatalogRejection:
            return rejected(model)
        if (worker.total and not cancel.is_set() and all(
                type(worker.total.get(k)) is int for k in ("input_tokens","output_tokens","cache_read_tokens"))):
            worker.cancel=None
            worker.timer=threading.Timer(IDLE_SECONDS,shutdown,args=(worker,))
            worker.timer.daemon=True
            with _lock:
                worker.timer.start()
                _idle,worker=worker,None
        return result
    finally:
        try:
            if worker:
                worker.close()
        finally:
            with _lock:
                _busy=False

