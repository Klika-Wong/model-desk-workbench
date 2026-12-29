"""Owner-managed MCP connections. No executable definitions are read from a project."""
import asyncio
import base64
from contextlib import asynccontextmanager, AsyncExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

from first_use import settings_dir, write_json

HOSTS = ("codex", "antigravity", "claude", "opencode", "workbuddy")
LOCK = threading.RLock()


def scope(project):
    return hashlib.sha256(os.path.normcase(str(Path(project).resolve())).encode()).hexdigest()


def config_path(key):
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise ValueError("无效的项目标识")
    return settings_dir() / "mcp-center" / (key + ".json")


def load(key):
    path = config_path(key)
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf8"))


def _venv_python(path):
    return (os.name == "posix" and path.parent.name == "bin"
            and re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", path.name)
            and (path.parent.parent / "pyvenv.cfg").is_file())


def validate(data):
    name = data.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,39}", name):
        raise ValueError("服务名需以英文字母开头，最多 40 位，仅支持字母、数字、下划线和短横线。")
    if name.lower() in ("personal-workbench", "constructor", "prototype", "tostring"):
        raise ValueError("此服务名已保留")
    kind = data.get("kind")
    env = data.get("env", [])
    if not isinstance(env, list) or len(env) > 20 or not all(
            isinstance(n, str) and re.fullmatch("[A-Z][A-Z0-9_]{0,79}", n) for n in env):
        raise ValueError("请只填写环境变量名，勿填写密钥值。")
    entry = dict(name=name, kind=kind, env=list(dict.fromkeys(env)))
    if kind == "stdio":
        exe = data.get("command", "")
        args = data.get("args", [])
        if not isinstance(exe, str) or not Path(exe).is_absolute() or not Path(exe).is_file():
            raise ValueError("请指定已安装的可执行文件绝对路径")
        if os.name == "nt" and Path(exe).suffix.lower() != ".exe":
            raise ValueError("请直接选择 .exe，不通过批处理启动。")
        if not isinstance(args, list) or len(args) > 64 or not all(
                isinstance(a, str) and len(a) <= 2048 and not re.search(
                    r"[\r\n\x00]|(?i:bearer\s|(?:api[_-]?key|password|token|secret|authorization)(?:=|\s|$)|://[^/ ]+@)", a)
                for a in args):
            raise ValueError("启动参数无效，请通过环境变量传递凭据。")
        program = Path(exe)
        target = program.resolve(strict=True)
        # Python finds pyvenv.cfg relative to the invoked executable. Resolving a
        # venv's final symlink here would silently switch to the system interpreter.
        if _venv_python(program) and program.is_symlink():
            entry.update(command=str(program.parent.resolve() / program.name), command_target=str(target))
        else:
            entry["command"] = str(target)
        entry["args"] = args
    elif kind == "http":
        url = data.get("url", "")
        parsed = urlsplit(url)
        local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
        if not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment or len(env) > 1 or (
                parsed.scheme != "https" and not (parsed.scheme == "http" and local)):
            raise ValueError("远程服务需要 HTTPS。仅本机可用 HTTP，地址不能包含凭据、查询或片段。")
        entry["url"] = url
    else:
        raise ValueError("不支持的 MCP 传输方式")
    return entry


def environment(name):
    value = os.environ.get(name)
    if not value and os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                value = winreg.QueryValueEx(key, name)[0]
        except OSError:
            pass
    return value


def credential(key, entry, name, value=None):
    # Bind saved values to both the Windows account and this project/service/variable.
    try:
        import win32crypt
        context = json.dumps([key, entry["name"], name]).encode()
        if value is not None:
            blob = win32crypt.CryptProtectData(value.encode(), None, context, None, None, 1)
            return base64.b64encode(blob).decode()
        blob = base64.b64decode(entry["sealed"][name], validate=True)
        return win32crypt.CryptUnprotectData(blob, context, None, None, 1)[1].decode()
    except Exception:
        raise ValueError("无法使用 Windows 凭据保护，请重新设置。") from None


def view(entry):
    public = {k:v for k,v in entry.items() if k not in ("sealed", "command_target")}
    public["tools"] = [dict(name=t["name"], readOnly=t["readOnly"]) for t in entry["tools"]]
    saved = list(entry.get("sealed", {}))
    return dict(public, saved=saved, missing=[n for n in entry["env"] if n not in saved and not environment(n)])


@asynccontextmanager
async def connect(entry, key, *, command_override=None):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    if "command_target" in entry:
        program = Path(entry["command"])
        if (not _venv_python(program) or not program.is_file()
                or program.resolve(strict=True) != Path(entry["command_target"])):
            raise ValueError("虚拟环境解释器已变更，请重新登记服务。")
    env = {}
    for n in entry["env"]:
        value = credential(key, entry, n) if n in entry.get("sealed", {}) else environment(n)
        if value:
            env[n] = value
    async with AsyncExitStack() as stack:
        if entry["kind"] == "stdio":
            quiet = stack.enter_context(open(os.devnull, "w"))
            command, args = command_override or (entry["command"], entry["args"])
            params = StdioServerParameters(command=command, args=args,
                                           cwd=str(Path.home()), env=env)
            transport = stdio_client(params, errlog=quiet)
        else:
            import httpx
            from mcp.client.streamable_http import streamable_http_client
            if entry["env"] and not env:
                raise ValueError("缺少远程认证环境变量")
            headers = {"Authorization": "Bearer " + next(iter(env.values()))} if env else {}
            local = urlsplit(entry["url"]).hostname in ("localhost", "127.0.0.1", "::1")
            client = await stack.enter_async_context(httpx.AsyncClient(
                headers=headers, timeout=httpx.Timeout(15,read=180), trust_env=not local))
            transport = streamable_http_client(entry["url"], http_client=client)
        async with transport as streams:
            async with ClientSession(*streams[:2]) as client:
                await client.initialize()
                yield client


async def tools(client):
    result, cursor = {}, None
    for _ in range(32):
        page = await client.list_tools(cursor=cursor)
        for tool in page.tools:
            if (not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", tool.name)
                    or tool.name in result or len(result) >= 512):
                raise ValueError("工具名称、数量或分页异常")
            result[tool.name] = tool
        cursor = page.nextCursor
        if not cursor:
            return result
    raise ValueError("工具分页超出限制")


def readonly(tool):
    return bool(tool.annotations and tool.annotations.readOnlyHint is True
                and tool.annotations.destructiveHint is not True)


def reuse_signature(tool):
    """Bind the approved local read tool to the exact declaration, including schema."""
    a = tool.annotations
    if not (readonly(tool) and a.destructiveHint is False and a.idempotentHint is True
            and a.openWorldHint is False):
        return None
    declaration = tool.model_dump(mode="json", exclude_none=True)
    return hashlib.sha256(json.dumps(declaration, sort_keys=True).encode()).hexdigest()


def reusable_entry(entry, host):
    if (not entry or entry.get("kind") != "stdio" or entry.get("env") or entry.get("sealed")
            or entry.get("ledger_mode") or entry.get("name","").lower().startswith("ledger_")):
        return False
    granted = set(permitted(entry, host, False))
    safe = {t["name"] for t in entry["tools"] if t["readOnly"] and t.get("reuseSignature")}
    return bool(granted) and granted <= safe and granted == set(entry["allowed"])


def warm_servers(project, specs):
    """Only the exact registered command and revision may use the read-only relay."""
    key = scope(project)
    registry = load(key)
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    result = {}
    for name, spec in specs.items():
        entry = registry.get(name)
        if not reusable_entry(entry, "codex"):
            return {}
        args = ["-B", str(Path(__file__).with_name("mcp_relay.py")), key, "codex", name,
                entry["revision"], "granted"]
        if entry["name"] != name or spec != dict(command=str(python), args=args):
            return {}
        result[name] = dict(spec, args=[*args[:-1], "warm_read"])
    return result


async def discover(entry, key):
    async with asyncio.timeout(20):
        async with connect(entry, key) as client:
            catalog = await tools(client)
            result = []
            for t in catalog.values():
                item = dict(name=t.name, readOnly=readonly(t))
                stamp = reuse_signature(t) if entry["kind"] == "stdio" else None
                if stamp:
                    item["reuseSignature"] = stamp
                result.append(item)
            return result


def history(key, record=None):
    path = config_path(key).with_suffix(".sqlite3")
    if record is None and not path.exists():
        return []
    from contextlib import closing
    with closing(sqlite3.connect(path,timeout=3)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS calls(at INTEGER, server TEXT, host TEXT, tool TEXT, status TEXT, ms INTEGER)")
        if record:
            db.execute("INSERT INTO calls VALUES(?,?,?,?,?,?)",(int(time.time()), *record))
            db.execute("DELETE FROM calls WHERE rowid <= (SELECT max(rowid) FROM calls)-500")
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("SELECT * FROM calls ORDER BY rowid DESC LIMIT 50")]


def manage(project, data=None):
    key = scope(project)
    if data is not None:
        if data.get("project") != str(project):
            raise ValueError("项目已切换，请重新打开 MCP 管理。")
        name, action = data.get("name"), data.get("action")
        if not isinstance(name, str):
            raise ValueError("请填写服务名")
        if action in ("add", "test"):
            entry = validate(data) if action == "add" else load(key).get(name)
            if not entry or entry.get("revision") != data.get("revision"):
                raise ValueError("服务已变更，请刷新")
            try:
                catalog = asyncio.run(discover(entry, key))
            except Exception:
                raise ValueError("MCP 连接失败，请检查启动参数、服务地址或环境变量。") from None
        with LOCK:
            registry = load(key)
            current = registry.get(name)
            if action == "add":
                if current or any(n.lower() == name.lower() for n in registry):
                    raise ValueError("该服务已存在")
                current = dict(entry, enabled=False, hosts=[], allowed=[], tools=catalog, checked=int(time.time()))
            elif not current or current["revision"] != data.get("revision"):
                raise ValueError("服务已变更，请刷新")
            elif action == "test":
                current.update(tools=catalog, checked=int(time.time()),
                               allowed=[t["name"] for t in catalog if t["name"] in current["allowed"]
                                        and any(p["name"] == t["name"] and p["readOnly"] == t["readOnly"]
                                                for p in current["tools"])])
            elif action in ("save_value","clear_value"):
                variable = data.get("variable")
                if variable not in current["env"]:
                    raise ValueError("请选择已登记的变量")
                if action == "clear_value":
                    current.get("sealed", {}).pop(variable, None)
                else:
                    value = data.get("value")
                    if not isinstance(value, str) or not 1 <= len(value) <= 8192 or any(c in value for c in "\r\n\0"):
                        raise ValueError("变量值无效")
                    current.setdefault("sealed", {})[variable] = credential(key,current,variable,value)
            elif action == "grant":
                hosts, allowed = data.get("hosts"), data.get("allowed")
                if (not isinstance(hosts,list) or not isinstance(allowed,list) or type(data.get("enabled")) is not bool
                        or not all(h in HOSTS for h in hosts)
                        or not all(n in [t["name"] for t in current["tools"]] for n in allowed)):
                    raise ValueError("请选择已发现的工具和支持的 Agent")
                if data["enabled"] and not (hosts and allowed):
                    raise ValueError("启用前请至少选择一个 Agent 和一个工具。")
                dedup_hosts = list(dict.fromkeys(hosts))
                mode, role = _grant_ledger_mode(project, current, dedup_hosts, data)
                current.update(hosts=dedup_hosts, allowed=list(dict.fromkeys(allowed)), enabled=data["enabled"])
                if mode == "isolated":
                    current.pop("ledger_mode", None)
                    current.pop("role", None)
                else:
                    current["ledger_mode"] = mode
                    if role:
                        current["role"] = role
                    else:
                        current.pop("role", None)
            elif action == "delete":
                del registry[name]
            else:
                raise ValueError("未知的 MCP 操作")
            if action != "delete":
                current["revision"] = uuid4().hex
                registry[name] = current
            write_json(config_path(key), registry)
    return dict(servers=[view(s) for s in load(key).values()],
                hosts=HOSTS, calls=history(key))


def _grant_ledger_mode(project, current, hosts, data):
    from ledger_route import valid_role, verified_ledger
    has_keys = any(k in data for k in ("ledger_mode", "shared", "role"))
    if not has_keys:
        mode = current.get("ledger_mode", "isolated")
        role = current.get("role", "")
    else:
        shared_flag = data.get("shared")
        raw_mode = data.get("ledger_mode")
        raw_role = data.get("role")
        if shared_flag is not None and type(shared_flag) is not bool:
            raise ValueError("共享安全模式参数无效")
        if raw_mode is not None and raw_mode not in ("isolated", "shared", "role"):
            raise ValueError("未知的 Ledger 连接模式")
        if raw_role is not None and not isinstance(raw_role, str):
            raise ValueError("持久角色名称无效")
        if shared_flag is True and (raw_mode in ("isolated", "role") or (raw_role or "").strip()):
            raise ValueError("共享安全模式不能同时启用持久私有角色")
        if raw_mode == "shared" and (shared_flag is False or (raw_role or "").strip()):
            raise ValueError("共享安全模式不能同时启用持久私有角色")
        if raw_mode == "isolated" and (raw_role or "").strip():
            raise ValueError("独立连接模式不能绑定持久私有角色")
        if shared_flag is True or raw_mode == "shared":
            mode, role = "shared", ""
        elif raw_mode == "role" or (raw_role is not None and raw_role != ""):
            mode, role = "role", raw_role or ""
        else:
            mode, role = "isolated", ""
    if mode != "isolated":
        name = current.get("name", "")
        target = hosts[0] if len(hosts) == 1 else (name.removeprefix("ledger_") if not data["enabled"] and not hosts else "")
        if target not in HOSTS or name != "ledger_" + target or (hosts and hosts != [target]):
            raise ValueError("仅单宿主 ledger_ 服务支持共享安全模式或持久角色")
        if mode == "role":
            if not valid_role(role):
                raise ValueError("持久角色需为小写字母开头的 1-48 位标识，不可使用保留名 author/worker/shared")
            if not verified_ledger(dict(current, hosts=[target]), project, target):
                raise ValueError("持久角色要求已验证的本机 Handoff Ledger 服务")
    return mode, role


def permitted(entry, host, restricted, *, shared=False):
    if not entry or not entry["enabled"] or host not in entry["hosts"]:
        return []
    is_shared = bool(shared or entry.get("ledger_mode") == "shared")
    if is_shared:
        from ledger_route import SHARED_LEDGER_TOOLS
    return [t["name"] for t in entry["tools"]
            if t["name"] in entry["allowed"]
            and (not restricted or t["readOnly"])
            and (not is_shared or t["name"] in SHARED_LEDGER_TOOLS)]


def servers(project, host, restricted=False, *, shared=False, role=None, turn_ref=None):
    from ledger_route import resolve_mode, verified_ledger
    from ledger_signals import valid_ref
    if type(shared) is not bool:
        raise ValueError("共享安全模式参数无效")
    if shared and role:
        raise ValueError("共享安全模式不能同时启用持久私有角色")
    if role is not None and role != "":
        resolve_mode({}, shared=False, role=role)
    if turn_ref is not None and turn_ref != "" and not valid_ref(turn_ref):
        raise ValueError("关联编号格式无效")
    key = scope(project)
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    result = {}
    for name, entry in load(key).items():
        policy = ""
        is_shared = False
        bound_ref = ""
        if name == "ledger_" + host:
            mode, active_role = resolve_mode(entry, shared=shared, role=role)
            if mode == "shared":
                is_shared = True
                policy = "shared"
            elif mode == "role":
                if not verified_ledger(entry, project, host):
                    raise ValueError("持久角色要求已验证的本机 Handoff Ledger 服务")
                policy = "role:" + active_role
            bound_ref = turn_ref or ""
        if permitted(entry, host, restricted, shared=is_shared):
            relay_args = ["-B", str(Path(__file__).with_name("mcp_relay.py")),
                          key, host, name, entry["revision"], "read" if restricted else "granted"]
            if policy or bound_ref:
                relay_args.append(policy)
            if bound_ref:
                relay_args.append(bound_ref)
            result[name] = dict(command=str(python), args=relay_args)
    return result


def acp(project, host, *, shared=False, role=None, turn_ref=None):
    return [dict(name=name, env=[], **server)
            for name, server in servers(project, host, shared=shared, role=role, turn_ref=turn_ref).items()]


def codex_config(specs):
    def literal(v):
        return json.dumps(v, ensure_ascii=False)
    return "mcp_servers={" + ",".join(
        literal(name) + "={command=" + literal(s["command"]) + ",args=" + literal(s["args"]) +
        ",startup_timeout_sec=30,tool_timeout_sec=180}" for name,s in specs.items()) + "}"
