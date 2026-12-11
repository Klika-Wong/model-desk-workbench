"""User-scoped discovery of the running desktop's project conversation API."""
import hashlib
import json
import os
import time
from pathlib import Path
from uuid import uuid4

import httpx


def ticket_path():
    key = hashlib.sha256(str(Path(__file__).resolve().parent).casefold().encode()).hexdigest()[:20]
    return Path(os.environ["LOCALAPPDATA"]) / "personal-workbench" / ("chat-" + key + ".bin")


def publish(port, credential):
    import win32crypt
    path = ticket_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix("." + uuid4().hex + ".tmp")
    data = json.dumps([port, credential]).encode()
    try:
        temp.write_bytes(win32crypt.CryptProtectData(data, None, None, None, None, 1))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def request(project, action, data):
    import win32crypt
    import pywintypes
    try:
        encrypted = ticket_path().read_bytes()
        port, credential = json.loads(win32crypt.CryptUnprotectData(encrypted, None, None, None, 1)[1])
        with httpx.Client(trust_env=False, timeout=10) as http:
            response = http.post(f"http://127.0.0.1:{int(port)}/api/v6/agy/agent",
                                 headers={"x-wb-chat": credential},
                                 json=dict(project=str(project), action=action, **data))
    except (OSError, ValueError, httpx.HTTPError, pywintypes.error):
        raise ValueError("请打开已登记此项目的个人中台，再连接项目对话。") from None
    result = response.json()
    if not response.is_success:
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
