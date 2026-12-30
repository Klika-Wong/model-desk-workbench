"""User-scoped discovery of the running desktop's project conversation API."""
import atexit
from datetime import timezone
import hashlib
import hmac
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import secrets
import time
from threading import Lock
from uuid import uuid4

from worktree_runner import _workbench_file_lock


CHAT_PATH = "/api/v6/agy/agent"


def ticket_path():
    key = hashlib.sha256(str(Path(__file__).resolve().parent).casefold().encode()).hexdigest()[:20]
    from first_use import settings_dir
    return settings_dir() / ("chat-" + key + ".bin")


def _process_birth(pid):
    import win32api
    import win32event
    import win32process
    # PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE
    handle = win32api.OpenProcess(0x101000, False, pid)
    try:
        if win32event.WaitForSingleObject(handle, 0) != win32event.WAIT_TIMEOUT:
            raise ValueError("桌面进程已退出")
        return win32process.GetProcessTimes(handle)["CreationTime"].astimezone(timezone.utc).isoformat()
    finally:
        handle.Close()


def publish(port, credential):
    import win32crypt
    path = ticket_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix("." + uuid4().hex + ".tmp")
    pid = os.getpid()
    data = json.dumps(dict(version=2, port=port, pid=pid, birth=_process_birth(pid), key=credential)).encode()
    sealed = win32crypt.CryptProtectData(data, None, None, None, None, 1)
    with _workbench_file_lock(path.with_suffix(".lock"), "桌面对话发现"):
        try:
            temp.write_bytes(sealed)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    return hashlib.sha256(sealed).digest()


def revoke(publication):
    path = ticket_path()
    with _workbench_file_lock(path.with_suffix(".lock"), "桌面对话发现"):
        try:
            current = path.read_bytes()
        except FileNotFoundError:
            return
        if hashlib.sha256(current).digest() == publication:
            path.unlink()


class DesktopPublication:
    """A server can stop before startup finishes or while HTTP requests are draining."""
    def __init__(self, port, key):
        self.port = port
        self.key = key
        self.lock = Lock()
        self.closed = False
        self.owner = None

    def __enter__(self):
        with self.lock:
            if not self.closed:
                self.owner = publish(self.port, self.key)
                atexit.register(self.close)
        return self

    def close(self):
        with self.lock:
            self.closed = True
            if self.owner is not None:
                revoke(self.owner)
                self.owner = None
                atexit.unregister(self.close)

    def __exit__(self, exc_type, exc_val, traceback):
        self.close()


def instance_proof(key, challenge, client_port):
    message = f"desktop-chat-v2/{challenge}/{client_port}".encode("ascii")
    return hmac.digest(key.encode(), message, "sha256").hex()


def request(project, action, data):
    if os.name != "nt":
        raise ValueError("桌面对话发现仅支持 Windows。")
    import pywintypes
    import win32crypt
    try:
        path = ticket_path()
        with _workbench_file_lock(path.with_suffix(".lock"), "桌面对话发现"):
            sealed = path.read_bytes()
        ticket = json.loads(win32crypt.CryptUnprotectData(sealed, None, None, None, 1)[1])
        if not isinstance(ticket, dict) or ticket.get("version") != 2:
            raise ValueError("请重新打开工作台以更新桌面对话票据")
        port, pid, key = ticket["port"], ticket["pid"], ticket["key"]
        if (type(port) is not int or not 0 < port < 65536 or type(pid) is not int or pid <= 0
                or not isinstance(key, str) or not key or _process_birth(pid) != ticket["birth"]):
            raise ValueError("桌面对话实例已变化")
        conn = HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.connect()
            conn.auto_open = 0  # Never reconnect between the proof and the authenticated POST.
            sock = conn.sock
            challenge = secrets.token_hex(16)
            expected = instance_proof(key, challenge, sock.getsockname()[1])
            conn.request("HEAD", CHAT_PATH, headers={"X-WB-Challenge": challenge})
            proof = conn.getresponse()
            proof.read()
            received = proof.getheader("X-WB-Proof", "").encode("latin1")
            if proof.status != 204 or conn.sock is not sock or not hmac.compare_digest(received, expected.encode()):
                raise ValueError("桌面对话实例核验失败")
            body = json.dumps(dict(project=str(project), action=action, **data)).encode("utf-8")
            conn.request("POST", CHAT_PATH, body, {"Content-Type": "application/json", "x-wb-chat": key})
            response = conn.getresponse()
            result = json.load(response)
            status = response.status
        finally:
            conn.close()
    except (OSError, ValueError, KeyError, OverflowError, HTTPException, pywintypes.error):
        raise ValueError("请重新打开已登记此项目的个人中台，再连接项目对话。") from None
    if not 200 <= status < 300:
        raise ValueError(result.get("error", "项目对话连接失败"))
    return result


def ask(project, data):
    """Prepare the bound lane; submit one prompt and return its receipt for polling."""
    model = data.get("model")
    if not model or not data.get("text", "").strip():
        raise ValueError("ask 需要指定型号和提示。")
    topic = data["topic"]
    expected = data.get("session") or data.get("resume_id")
    if data.get("session") and (data.get("fresh") or data.get("resume_id") not in (None, "", expected)):
        raise ValueError("新建与恢复参数无效。")

    def ready(state):
        deadline = time.monotonic() + 25
        while state["phase"] in ("connecting", "selecting") and time.monotonic() < deadline:
            time.sleep(.25)
            state = request(project, "state", {"topic": topic, "workdir": data.get("workdir") or str(project)})
            if state["topic"] != topic:
                raise ValueError("会话主题已变化。")
        return state

    connect_data = {key: data[key] for key in ("topic", "resume_id", "fresh", "workdir") if key in data}
    if expected:
        connect_data["resume_id"] = expected
    state = ready(request(project, "connect", connect_data))
    if state.get("error_kind") == "transport" and not state.get("retry_after_seconds"):
        # Only retry a broken handshake before any native session operation.
        state = ready(request(project, "connect", connect_data))
    if state["phase"] != "ready":
        raise ValueError(state.get("error") or "管线尚未就绪或正在执行，本次提示尚未提交。")
    if model not in {item["id"] for item in state["models"]}:
        raise ValueError("指定型号不在本会话目录中。")
    if data.get("workdir") and Path(state.get("workdir", "")) != Path(data["workdir"]):
        raise ValueError("宿主执行目录与请求不一致，请检查工作台版本并重新连接。")
    sid = state["session"]
    if expected and sid != expected:
        raise ValueError("会话已变化，请核对会话后重试。")
    args = dict(topic=topic, session=sid, model=model, workdir=data.get("workdir") or str(project))
    if state["model"] != model:
        state = ready(request(project, "model", args))
    if state["phase"] != "ready" or state["model"] != model or state["session"] != sid:
        raise ValueError(state.get("error") or "选定型号或会话未确认，未提交提示。")
    return request(project, "prompt", dict(data, session=sid))
