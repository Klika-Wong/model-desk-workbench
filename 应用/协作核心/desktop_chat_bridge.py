"""User-scoped discovery of the running desktop's project conversation API."""
import hashlib
import json
import os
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
        raise ValueError("请打开个人中台并选中此项目，再连接项目对话。") from None
    result = response.json()
    if not response.is_success:
        raise ValueError(result.get("error", "项目对话连接失败"))
    return result
