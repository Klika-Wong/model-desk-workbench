"""Per-user, per-client credential bindings for launches owned by the workbench."""
import base64
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

from first_use import settings_dir, write_json

# Sources identify a single provider credential. Never accept credential names or URLs from a request.
HOSTS = {"gemini": ("Gemini CLI", "GEMINI_API_KEY"), "claude": ("Claude Code", "ANTHROPIC_API_KEY")}
GOOGLE_KEYRING = "gemini-api:api-key"


def _path(host):
    if host not in HOSTS:
        raise ValueError("不支持此客户端的密钥配置")
    return settings_dir() / "harness-keys" / (host + ".json")


def _record(host):
    try:
        return json.loads(_path(host).read_text(encoding="utf8"))
    except FileNotFoundError:
        return {"mode": "off"}


def _has_google_reference():
    # cmdkey lists metadata for one named target, without loading its secret.
    if os.name != "nt" or not os.environ.get("SystemRoot"):
        return False
    command = Path(os.environ["SystemRoot"]) / "System32" / "cmdkey.exe"
    try:
        result = subprocess.run([str(command), "/list:" + GOOGLE_KEYRING], capture_output=True,
                                timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return False
    target = GOOGLE_KEYRING.encode("ascii")
    return result.returncode == 0 and any(line[:1].isspace() and line.rstrip().endswith(target)
                                         for line in result.stdout.splitlines())


def _sources(host, discover=True):
    names = [HOSTS[host][1]]
    if host == "gemini":
        names.append("GOOGLE_API_KEY")
    sources = [{"id": n, "label": n} for n in names if os.environ.get(n)]
    if host == "gemini" and os.name == "nt" and (not discover or _has_google_reference()):
        sources.append({"id": GOOGLE_KEYRING, "label": "gemini-api · Windows Credential Manager"})
    return sources


def session_scope(host, model):
    if host not in HOSTS or (host == "claude" and model.startswith("ollama/")):
        return ""
    record = _record(host)
    return "/key/" + record["binding"] if record.get("binding") else ""


def status():
    hosts = []
    for host, (label, _) in HOSTS.items():
        record = _record(host)
        hosts.append(dict(id=host, label=label, mode=record["mode"],
                          source=record.get("source", ""), sources=_sources(host)))
    return {"hosts": hosts}


def _validate(key):
    if not isinstance(key, str) or not (1 <= len(key) <= 4096) or not key.isascii() or not all(33 <= ord(c) <= 126 for c in key):
        raise ValueError("密钥无效，请重新输入")
    return key


def _source_key(host, source):
    if source not in {s["id"] for s in _sources(host, discover=False)}:
        raise ValueError("所选凭据来源不可用")
    if source != GOOGLE_KEYRING:
        return _validate(os.environ.get(source))
    import win32cred
    try:
        data = win32cred.CredRead(GOOGLE_KEYRING, win32cred.CRED_TYPE_GENERIC)["CredentialBlob"]
        key = data.decode("utf-16-le" if b"\0" in data else "utf-8") if isinstance(data, bytes) else data
        return _validate(key)
    except Exception:
        raise ValueError("无法使用 gemini-api 的 Windows 凭据") from None


def save(data):
    host, mode = data.get("host"), data.get("mode")
    target = _path(host)
    if mode == "off":
        target.unlink(missing_ok=True)
    elif mode == "auto":
        source = data.get("source")
        if source not in {s["id"] for s in _sources(host)}:
            raise ValueError("所选凭据来源不可用")
        previous = _record(host)
        if previous.get("mode") != mode or previous.get("source") != source:
            write_json(target, dict(mode=mode, source=source, binding=uuid4().hex))
    elif mode == "manual":
        if os.name != "nt":
            raise ValueError("手动保存密钥仅支持 Windows，请选择已有的环境变量。")
        import win32crypt
        secret = _validate(data.get("key"))
        sealed = win32crypt.CryptProtectData(secret.encode("ascii"), None, host.encode(), None, None, 1)
        write_json(target, dict(mode=mode, binding=uuid4().hex, sealed=base64.b64encode(sealed).decode("ascii")))
    else:
        raise ValueError("请选择凭据配置方式")
    return status()


def isolate_environment(env):
    # Opt-in environment sources otherwise flow into every sibling CLI by normal OS inheritance.
    selected = set()
    for host in HOSTS:
        record = _record(host)
        if record.get("mode") == "auto" and record.get("source") in ("GOOGLE_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
            selected.add(record["source"].upper())
    return {k: v for k, v in env.items() if k.upper() not in selected}


def launch_env(host, env, *, expected_scope=None):
    """The caller supplies the child's environment. The parent environment is never modified."""
    record = _record(host)
    scope = "/key/" + record["binding"] if record.get("binding") else ""
    if expected_scope is not None and scope != expected_scope:
        raise ValueError("本轮准备期间密钥绑定已变更，请重新发送")
    if record["mode"] == "off":
        return env
    if record["mode"] == "auto":
        key = _source_key(host, record.get("source"))
    elif record["mode"] == "manual":
        if os.name != "nt":
            raise ValueError("无法在本机打开 Windows 加密的密钥，请重新选择凭据来源。")
        import win32crypt
        try:
            protected = base64.b64decode(record["sealed"], validate=True)
            key = win32crypt.CryptUnprotectData(protected, host.encode(), None, None, 1)[1].decode("ascii")
        except Exception:
            raise ValueError("无法解密已保存的绑定，请重新配置") from None
    else:
        raise ValueError("凭据配置无效")
    child = env.copy()
    if host == "gemini":
        for name in ("GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GEMINI_CUSTOM_HEADERS",
                     "GEMINI_API_KEY_AUTH_MECHANISM", "GOOGLE_GENAI_API_VERSION"):
            child.pop(name, None)
        child.update(GEMINI_CLI_AUTH_OVERRIDE="gemini-api-key",
                     GOOGLE_GEMINI_BASE_URL="https://generativelanguage.googleapis.com")
    else:
        for name in ("ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS",
                     "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY"):
            child.pop(name, None)
        child["ANTHROPIC_BASE_URL"] = "https://api.anthropic.com"
    child[HOSTS[host][1]] = key
    return child


class BoundOutput:
    """Remove the bound key from host output before any client or ledger sees it."""
    def __init__(self, host, base, child):
        self.key = child[HOSTS[host][1]] if child is not base else ""
        self.tail = ""

    def clean(self, text):
        if not self.key:
            return text
        escaped = json.dumps(self.key, ensure_ascii=False)[1:-1]
        return text.replace(escaped, "[REDACTED]").replace(self.key, "[REDACTED]")

    def feed(self, text):
        if not self.key:
            return text
        visible = (self.tail + text).replace(self.key, "[REDACTED]")
        self.tail = ""
        # A model delta can end halfway through the credential.
        for size in range(min(len(self.key)-1, len(visible)), 0, -1):
            if visible.endswith(self.key[:size]):
                self.tail = visible[-size:]
                return visible[:-size]
        return visible

    def finish(self):
        tail, self.tail = self.tail, ""
        return tail
