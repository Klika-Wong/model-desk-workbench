"""GitHub account names and branch discovery for the desktop library. GCM owns credentials."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading

GITHUB = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")
LOGIN_LOCK = threading.Lock()
HOST = "https://github.com"
GCM_FLAGS = ["-c", "credential.helper=", "-c", "credential.helper=manager", "-c", "http.extraHeader="]


class AuthorizationRequired(ValueError):
    pass


def username(value):
    if not isinstance(value, str) or not USERNAME.fullmatch(value):
        raise ValueError("请选择 GitHub 账号")
    return value


def repository(value):
    remote = str(value).strip().rstrip("/")
    if not GITHUB.fullmatch(remote) or any(part in {".", ".."} for part in remote.split("/")):
        raise ValueError("请输入 GitHub 仓库 HTTPS 地址")
    return remote


def remote_for(account, remote):
    return repository(remote).replace(HOST, "https://" + username(account) + "@github.com", 1)


def run(args, *, interactive=False):
    env = os.environ.copy()
    env.update(LC_ALL="C", LANG="C", GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Always" if interactive else "Never")
    try:
        command = ["git", *args]
        if interactive and os.name == "nt":
            # Run the helper itself so the browser callback listener ends on timeout.
            helper = shutil.which("git-credential-manager")
            if not helper:
                exec_path = subprocess.run(["git", "--exec-path"], capture_output=True, check=True, timeout=5,
                                           creationflags=subprocess.CREATE_NO_WINDOW).stdout.decode().strip()
                bundled = Path(exec_path).parents[1] / "bin" / "git-credential-manager.exe"
                if bundled.is_file():
                    helper = str(bundled)
            if helper:
                command = [helper, *args[1:]]
        output = subprocess.DEVNULL if interactive else subprocess.PIPE
        return subprocess.run(command, cwd=tempfile.gettempdir(), stdin=subprocess.DEVNULL,
                              stdout=output, stderr=output, env=env,
                              timeout=180 if interactive else 25,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError:
        raise ValueError("请安装包含 Git Credential Manager 的 Git，再连接 GitHub") from None
    except subprocess.TimeoutExpired:
        raise ValueError("GitHub 操作超时，请返回设置重试") from None


def accounts():
    result = run(["credential-manager", "github", "list", "--url", HOST, "--no-ui"])
    if result.returncode:
        raise ValueError("无法读取 GitHub 账号，请检查 Git Credential Manager 是否可用")
    return sorted({line for line in result.stdout.decode("utf-8-sig").splitlines() if USERNAME.fullmatch(line)},
                  key=str.casefold)


def require_account(account):
    name = username(account)
    if name.casefold() not in {item.casefold() for item in accounts()}:
        raise AuthorizationRequired("GitHub 需要重新连接，请在知识库设置中授权")
    return name


def login(account=""):
    if not LOGIN_LOCK.acquire(blocking=False):
        raise ValueError("已有 GitHub 登录正在进行，请先完成浏览器授权")
    try:
        previous = accounts()
        args = ["credential-manager", "github", "login", "--url", HOST, "--browser", "--force"]
        if account:
            args.extend(["--username", username(account)])
        if run(args, interactive=True).returncode:
            raise ValueError("GitHub 登录未完成，请重试")
        names = accounts()
        added = [n for n in names if n not in previous]
        # GCM's --username is a browser login hint. Multiple cached accounts
        # can remain after authorization, so let the user pick ambiguous results.
        selected = added[0] if len(added) == 1 else names[0] if len(names) == 1 else ""
        if not names:
            raise AuthorizationRequired("请使用所选 GitHub 账号重新授权")
        return dict(accounts=names, selected=selected)
    finally:
        LOGIN_LOCK.release()


def check_access(stderr):
    message = stderr.lower()
    if any(marker in message for marker in (b"authentication failed", b"error: 401", b"terminal prompts disabled",
                                              b"interactivity has been disabled", b"could not read username")):
        raise AuthorizationRequired("GitHub 需要重新连接，请在知识库设置中授权")


def branches(account, remote):
    target = remote_for(require_account(account), remote)
    result = run([*GCM_FLAGS, "ls-remote", "--symref", target, "HEAD", "refs/heads/*"])
    if result.returncode:
        check_access(result.stderr)
        raise ValueError("无法读取仓库，请检查地址、账号访问权限和网络")
    names, default = set(), ""
    for line in result.stdout.decode("utf-8").splitlines():
        value, sep, ref = line.partition("\t")
        if sep and ref == "HEAD" and value.startswith("ref: refs/heads/"):
            default = value.removeprefix("ref: refs/heads/")
        elif sep and ref.startswith("refs/heads/"):
            names.add(ref.removeprefix("refs/heads/"))
    return dict(branches=sorted(names), default=default if default in names else "")

