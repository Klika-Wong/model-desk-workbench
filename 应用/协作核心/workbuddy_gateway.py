"""Loopback Anthropic Messages gateway for an explicitly configured WorkBuddy provider."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import sys
import tempfile
import time
import uuid

import httpx
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

ROOT = Path(__file__).resolve().parents[2]
PORT = 18779
BASE = f"http://127.0.0.1:{PORT}"
MAGPIE = "http://127.0.0.1:3425"
_WINDOWS_ONLY = "WorkBuddy 本机模型网关仅支持 Windows。"


class GatewayUnavailable(ValueError):
    pass


def _require_windows():
    if os.name != "nt":
        raise GatewayUnavailable(_WINDOWS_ONLY)


def local_settings():
    _require_windows()
    from win32com.shell import shell, shellcon
    return Path(shell.SHGetFolderPath(0, shellcon.CSIDL_LOCAL_APPDATA, 0, 0)) / "PersonalWorkbench"


def relay_key():
    directory = local_settings()
    import win32crypt
    directory.mkdir(exist_ok=True)
    file = directory / "relay.dpapi"
    if not file.exists():
        blob = win32crypt.CryptProtectData(secrets.token_urlsafe(32).encode(), None, None, None, None, 1)
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
            temp.write(blob)
        try:
            os.link(temp.name, file)
        except FileExistsError:
            pass
        finally:
            Path(temp.name).unlink()
    return win32crypt.CryptUnprotectData(file.read_bytes(), None, None, None, 1)[1].decode()


def authorize():
    from workbuddy_executor import authorize_native_chat
    settings = json.loads((ROOT / ".workbench/workflow.json").read_bytes())
    if settings.get("enabled") is not True:
        raise ValueError("工作台已停用模型派发")
    authorize_native_chat(settings)


def upstream():
    base = os.environ.get("WORKBENCH_WORKBUDDY_BASE_URL", "").strip().rstrip("/")
    if base and base != MAGPIE:
        raise ValueError("工作台仅允许固定的本机 Magpie 地址")
    _require_windows()
    from compatible_endpoint import state
    endpoint = state()
    if endpoint["kind"] == "local":
        return "http://127.0.0.1:" + str(endpoint["port"])
    from magpie_offline import require_listener
    require_listener()
    return MAGPIE


def failure(status, kind, message):
    return JSONResponse({"type": "error", "error": {"type": kind, "message": message}}, status_code=status)


async def relay(request):
    if request.headers.get("host") != f"127.0.0.1:{PORT}" or request.headers.get("origin"):
        return failure(403, "permission_error", "仅接受本机客户端")
    supplied = request.headers.get("x-api-key") or request.headers.get("authorization", "").removeprefix("Bearer ")
    try:
        expected_key = await run_in_threadpool(relay_key)
    except GatewayUnavailable as exc:
        return failure(503, "api_error", str(exc))
    if not hmac.compare_digest(supplied.encode(), expected_key.encode()):
        return failure(401, "authentication_error", "需要本机网关凭据")
    from first_use import gateway_disabled
    if not getattr(app.state, "standalone", False) and await run_in_threadpool(gateway_disabled):
        return failure(503, "api_error", "本机模型网关已在设置中关闭")
    if request.url.path == "/workbuddy/desktop-models":
        return JSONResponse(await run_in_threadpool(desktop_models))
    policy_errors = (ValueError, OSError, subprocess.TimeoutExpired)
    key_errors = (ValueError, OSError)
    if os.name == "nt":
        import pywintypes
        policy_errors += (pywintypes.com_error,)
        key_errors += (pywintypes.error,)
    try:
        base = await run_in_threadpool(upstream)
    except policy_errors:
        unavailable = failure(503, "api_error", "仅本机策略未就绪，已停止转发")
        unavailable.headers["x-workbench-state"] = "offline_policy"
        return unavailable
    if request.method == "POST":
        try:
            await run_in_threadpool(authorize)
        except ValueError as exc:
            return failure(403, "permission_error", str(exc))
    headers = {k: request.headers[k] for k in ("anthropic-version", "anthropic-beta", "content-type", "content-length", "accept")
               if k in request.headers}
    headers.setdefault("anthropic-version", "2023-06-01")
    headers["accept-encoding"] = "identity"
    try:
        from compatible_endpoint import local_key
        from urllib.parse import urlsplit
        key = await run_in_threadpool(
            lambda: magpie_key() if base == MAGPIE else local_key(urlsplit(base).port)
        )
        if key:
            headers["x-api-key"] = key
    except key_errors:
        return failure(503, "api_error", "本机上游凭据不可用")
    client = await run_in_threadpool(httpx.AsyncClient, trust_env=False, timeout=httpx.Timeout(180, connect=8))
    try:
        req = client.build_request(request.method, base + request.url.path, params=request.query_params.multi_items(),
                                   headers=headers, content=request.stream() if request.method == "POST" else None)
        result = await client.send(req, stream=True)
    except httpx.RequestError as exc:
        from network_monitor import issue
        await run_in_threadpool(issue, "relay", type(exc).__name__)
        await client.aclose()
        return failure(502, "api_error", "WorkBuddy 上游连接失败")
    except BaseException:
        await client.aclose()
        raise
    if result.status_code >= 400:
        from network_monitor import issue
        await run_in_threadpool(issue, "relay", "upstream_response", result.status_code)
    async def body():
        try:
            async for block in result.aiter_bytes():
                yield block
        except httpx.HTTPError as exc:
            from network_monitor import issue
            await run_in_threadpool(issue, "relay", type(exc).__name__)
            raise  # Terminate the downstream stream without signalling a clean EOF.

    passed = {k: result.headers[k] for k in ("content-type", "request-id", "retry-after") if k in result.headers}
    async def stream(scope, receive, send):
        try:
            await StreamingResponse(body(), status_code=result.status_code, headers=passed)(scope, receive, send)
        finally:
            await result.aclose()
            await client.aclose()
    return stream


def magpie_key():
    _require_windows()
    import win32crypt
    return win32crypt.CryptUnprotectData((local_settings() / "magpie-key.dpapi").read_bytes(),
                                         None, None, None, 1)[1].decode()


def desktop_models():
    _require_windows()
    picker = Path(__file__).with_name("workbuddy_gui.py")
    venv_python = ROOT / ".runtime/venv/Scripts/python.exe"
    python = str(venv_python) if venv_python.is_file() else sys.executable
    try:
        result = subprocess.run([python, str(picker), "list"], capture_output=True,
                                timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return {"source": "desktop", **json.loads(result.stdout)}
    except subprocess.TimeoutExpired:
        return {"source": "desktop", "state": "picker_timeout"}
    except (OSError, ValueError):
        return {"source": "desktop", "state": "picker_unavailable"}


app = Starlette(routes=[Route("/workbuddy/desktop-models", relay), Route("/v1/models", relay), Route("/v1/messages", relay, methods=["POST"]),
                        Route("/v1/messages/count_tokens", relay, methods=["POST"])])


def request_local(path, payload=None):
    headers = {"x-api-key": relay_key(), "anthropic-version": "2023-06-01"}
    try:
        with httpx.Client(trust_env=False, timeout=185) as client:
            r = (client.get(BASE + path, headers=headers) if payload is None else
                 client.post(BASE + path, headers=headers, json=payload))
            if not r.is_success:
                return {"state": r.headers.get("x-workbench-state", "unavailable"), "http_status": r.status_code}
            return r.json()
    except (httpx.RequestError, ValueError):
        return {"state": "unreachable"}


def ask_project(project, payload, task_id=""):
    """Record one local Messages request in the bound project. Keep conversation bodies out of the ledger."""
    from call_ledger import CallLedger

    ledger = CallLedger(project)
    if task_id:
        with ledger.exchange.connect() as db:
            if not db.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
                raise ValueError("当前项目找不到该协作任务")

    call_id = "wb-ask-" + uuid.uuid4().hex
    source = "workbuddy-messages"
    ledger.begin(call_id, dict(task_id=task_id or "project:workbuddy", phase="unknown", attempt=1,
                               agent="workbuddy", model=payload["model"], usage_profile=source,
                               record_origin=source))
    started = time.monotonic()
    outcome = "interrupted"
    usage = {}
    route = {}
    try:
        reply = request_local("/v1/messages", payload)
        if isinstance(reply, dict):
            if isinstance(reply.get("usage"), dict):
                usage = reply["usage"]
            model = reply.get("model")
            if isinstance(model, str) and 0 < len(model) <= 200:
                route["applied_config"] = dict(host="workbuddy", model=model)
            if reply.get("state") != "unreachable":
                content = reply.get("content")
                answered = isinstance(content, list) and any(isinstance(part, dict)
                    and part.get("type") == "text" and isinstance(part.get("text"), str)
                    and part["text"].strip() for part in content)
                outcome = "completed" if answered and not reply.get("error") else "failed"
        return reply
    finally:
        observations = []
        for metric, field in (("input_tokens", "input_tokens"), ("output_tokens", "output_tokens"),
                              ("cache_read_tokens", "cache_read_input_tokens"),
                              ("cache_write_tokens", "cache_creation_input_tokens")):
            value = usage.get(field)
            actual = type(value) is int and value >= 0
            observations.append(dict(id=call_id, metric=metric, value=value if actual else None,
                                     quality="actual" if actual else "unknown", source=source))
        ledger.finish(call_id, outcome, round((time.monotonic() - started) * 1000), observations, route=route)


def _event_prefix():
    from first_use import settings_dir
    identity = os.path.normcase(str(ROOT)) + "|" + os.path.normcase(str(settings_dir()))
    return "Local\\ModelDeskGateway-" + hashlib.sha256(identity.encode()).hexdigest()


_desktop_process = None
_desktop_lock = threading.Lock()


def gateway_exit_notice(code):
    if code == 2:
        return "本机网关端口已被占用，请检查已有监听程序。"
    return "本机网关启动失败，请检查网关配置。" if code else ""


def gateway_binding_exists():
    if os.name != "nt":
        return False  # No Windows named event can exist here.
    import pywintypes
    import win32con
    import win32event
    import winerror
    try:
        event = win32event.OpenEvent(win32con.SYNCHRONIZE, False, _event_prefix() + "-bound")
    except pywintypes.error as exc:
        if exc.winerror != winerror.ERROR_FILE_NOT_FOUND:
            raise
        return False
    event.Close()
    return True


def wait_for_gateway_binding(process, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        code = process.poll()
        notice = gateway_exit_notice(code)
        if notice:
            return notice
        if gateway_binding_exists():
            return ""
        if code is not None:
            return "桌面网关已经退出，当前未确认可用的网关实例。"
        time.sleep(.05)
    return "尚未确认桌面网关已绑定端口，请检查网关状态。"


def desktop_gateway_notice():
    with _desktop_lock:
        if _desktop_process is None and os.name != "nt":
            return _WINDOWS_ONLY
        code = _desktop_process.poll() if _desktop_process is not None else None
    notice = gateway_exit_notice(code)
    if notice:
        return notice
    if code is not None and not gateway_binding_exists():
        return "桌面网关已经退出，当前未确认可用的网关实例。"
    return ""


def start_desktop_gateway():
    _require_windows()
    from task_process import TaskProcess
    global _desktop_process
    with _desktop_lock:
        if _desktop_process is None or _desktop_process.poll() is not None:
            _desktop_process = TaskProcess(
                [sys.executable, str(Path(__file__).resolve()), "serve"], cwd=ROOT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return _desktop_process


def stop_desktop_gateway(*, owned_only=False):
    _require_windows()
    if owned_only:
        with _desktop_lock:
            if _desktop_process is not None:
                _desktop_process.stop_windows_tree()
        return ""

    import pywintypes
    import win32con
    import win32event
    import winerror
    prefix = _event_prefix()
    try:
        stopped = win32event.OpenEvent(win32con.SYNCHRONIZE, False, prefix + "-stopped")
    except pywintypes.error as exc:
        if exc.winerror != winerror.ERROR_FILE_NOT_FOUND:
            raise
    else:
        try:
            stop = win32event.CreateEvent(None, True, False, prefix + "-stop")
            try:
                win32event.SetEvent(stop)
                if win32event.WaitForSingleObject(stopped, 8000) == win32event.WAIT_TIMEOUT:
                    return "桌面网关正在结束连接，端口释放后可独立启动。"
            finally:
                stop.Close()
        finally:
            stopped.Close()
    with socket.socket() as probe:
        probe.settimeout(.25)
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:
            return "端口仍有独立网关或其他实例监听。请在该实例中管理。"
    return ""


def _bind_gateway_socket():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", PORT))
        sock.listen(128)
        return sock
    except OSError:
        sock.close()
        return None


def serve(*, standalone=False):
    _require_windows()
    import uvicorn
    app.state.standalone = standalone
    relay_key()
    config = uvicorn.Config(app, host="127.0.0.1", port=PORT, access_log=False,
                            proxy_headers=False, log_config=None)
    server = uvicorn.Server(config)
    if standalone:
        sock = _bind_gateway_socket()
        if sock is None:
            raise SystemExit("本机网关端口已被占用。请检查已开的网关或占用端口的程序。")
        try:
            server.run(sockets=[sock])
        finally:
            sock.close()
        return

    import win32api
    import win32event
    import winerror
    from first_use import network
    prefix = _event_prefix()
    stopped = win32event.CreateEvent(None, True, False, prefix + "-stopped")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        stopped.Close()
        return
    try:
        stop = win32event.CreateEvent(None, True, False, prefix + "-stop")
        try:
            if not network()["gateway"]:
                return
            sock = _bind_gateway_socket()
            if sock is None:
                raise SystemExit(2)
            def wait_for_stop():
                win32event.WaitForSingleObject(stop, win32event.INFINITE)
                server.should_exit = True
            watcher = threading.Thread(target=wait_for_stop, daemon=True)
            watcher.start()
            try:
                bound = win32event.CreateEvent(None, True, True, prefix + "-bound")
                try:
                    server.run(sockets=[sock])
                finally:
                    bound.Close()
            finally:
                win32event.SetEvent(stop)
                watcher.join()
                sock.close()
        finally:
            stop.Close()
    finally:
        win32event.SetEvent(stopped)
        stopped.Close()


if __name__ == "__main__":
    if os.name != "nt":
        sys.exit(_WINDOWS_ONLY)
    if sys.argv[1:] == ["credential"]:
        print(relay_key())
    elif sys.argv[1:] == ["serve"]:
        serve()
    else:
        sys.exit("Usage: workbuddy_gateway.py serve | credential")
