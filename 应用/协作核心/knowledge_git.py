"""Synchronize the library namespace, preserving all other remote tree entries."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import uuid

import knowledge_github as github
from memory_flow import _unlinked

LIMIT = 1_400_000
EXTENSIONS = {".png", ".jpg", ".jpeg", ".pdf", ".txt"}
RESERVED = re.compile(r"(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)")


EXCLUDED = {"node_modules", "__pycache__", "venv", "dist", "build"}


def valid_part(part):
    return (part and not part.startswith(".") and not part.endswith((" ", ".")) and not RESERVED.match(part)
            and part.casefold() not in EXCLUDED and not re.search(r'[<>:"\\|?*\x00-\x1f]', part))


def allowed(name, all_markdown=False):
    parts = name.split("/")
    if not all(valid_part(p) for p in parts):
        return False
    ext = Path(parts[-1]).suffix.lower()
    if ext == ".md":
        return all_markdown or len(parts) == 2 and parts[0] == "条目"
    return len(parts) == 2 and parts[0] == "附件" and ext in EXTENSIONS


def local_files(root, all_markdown=False):
    result = {}
    _unlinked(root)
    if all_markdown:
        for folder, children, leaves in os.walk(root):
            parent = Path(folder)
            children[:] = [n for n in children if valid_part(n) and not (parent/n).is_symlink()
                           and not (parent/n).is_junction()]
            for leaf in leaves:
                path = parent / leaf
                name = path.relative_to(root).as_posix()
                if allowed(name, True):
                    _unlinked(path)
                    result[name] = path
    else:
        for group in ("条目", "附件"):
            folder = root / group
            _unlinked(folder)
            if folder.is_dir():
                for path in folder.iterdir():
                    name = group + "/" + path.name
                    if allowed(name):
                        _unlinked(path)
                        if path.is_file():
                            result[name] = path
    return result


def read_file(path):
    _unlinked(path)
    if path.stat().st_nlink > 1:
        raise ValueError("知识库不读取硬链接文件")
    if path.stat().st_size > LIMIT:
        raise ValueError("单个知识库文件超过大小限制")
    return path.read_bytes()


def check_content(name, content):
    from github_backup import _SECRET_ASSIGNMENT_RE, _SECRET_RE
    text = content.decode("utf-8", errors="ignore")
    if _SECRET_ASSIGNMENT_RE.search(text) or _SECRET_RE.search(text):
        raise ValueError("文件可能含凭据，请先脱敏：" + name)


def atomic_write(path, content):
    _unlinked(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + uuid.uuid4().hex)
    try:
        temp.write_bytes(content)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def blob_id(content):
    return hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest()


def sync(root, cache, remote, branch, base, all_markdown=False, *, account=""):
    """The private Git object store has no checked-out repository or user staging area."""
    if account:
        remote = github.remote_for(account, remote)
    credentials = github.GCM_FLAGS if account else []
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as scratch:
        env = os.environ.copy()
        env.update(GIT_INDEX_FILE=str(Path(scratch) / "index"), GIT_TERMINAL_PROMPT="0",
                   GCM_INTERACTIVE="Never", GIT_NO_REPLACE_OBJECTS="1")

        def git(*args, data=None, optional=False):
            cmd = ["git", *credentials, "-c", "core.hooksPath=" + scratch, "-c", "user.name=Workbench",
                   "-c", "user.email=workbench@localhost", "--git-dir=" + str(cache / "objects.git"), *args]
            result = subprocess.run(cmd, input=data, capture_output=True, env=env, timeout=45,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode and not (optional and result.returncode == 2):
                if account:
                    github.check_access(result.stderr)
                raise ValueError("Git 同步未完成，请核对网络、仓库权限、分支保护或远端并发修改。")
            return result.stdout

        git("init", "--bare")
        ref = "refs/heads/" + branch
        git("check-ref-format", ref)
        head = None
        if git("ls-remote", "--exit-code", "--heads", remote, ref, optional=True):
            git("fetch", "--no-tags", remote, ref)
            head = git("rev-parse", "FETCH_HEAD").decode().strip()

        def tree(commit):
            entries = {}
            if commit:
                scope = [] if all_markdown else ["--", "条目", "附件"]
                for line in git("ls-tree", "-rz", commit, *scope).split(b"\0"):
                    if not line:
                        continue
                    meta, raw = line.split(b"\t", 1)
                    name = raw.decode("utf-8")
                    if allowed(name, all_markdown):
                        mode, _, oid = meta.split()
                        if mode != b"100644":
                            raise ValueError("知识库仅支持普通资料文件")
                        entries[name] = oid.decode()
            return entries

        if base and not head:
            raise ValueError("远端分支已移除，请检查绑定后重新同步")
        before, upstream = tree(base), tree(head)
        paths = local_files(root, all_markdown)
        local = {name: blob_id(read_file(path)) for name, path in paths.items()}
        names = set(local) | set(upstream) | set(before)
        if len({n.casefold() for n in names}) != len(names):
            raise ValueError("文件名仅大小写不同，请在 GitHub 或本地统一名称")
        downloads, uploads, conflicts = [], [], []
        for name in sorted(names):
            ours, theirs, old = local.get(name), upstream.get(name), before.get(name)
            if ours == theirs:
                continue
            if ours == old:
                downloads.append(name)
            elif theirs == old:
                uploads.append(name)
            else:
                conflicts.append(name)
        if conflicts:
            raise ValueError("双方都修改了同一文件，请对照 GitHub 与本地内容并将两端调整为一致后重试：" + "、".join(conflicts))
        if head:
            git("read-tree", head)
        else:
            git("read-tree", "--empty")
        incoming = {}
        for name in downloads:
            oid = upstream.get(name)
            if oid and int(git("cat-file", "-s", oid)) > LIMIT:
                raise ValueError("远端文件超出单文件大小限制")
            incoming[name] = git("cat-file", "blob", oid) if oid else None
        for name in uploads:
            if name in local:
                content = read_file(paths[name])
                if blob_id(content) != local[name]:
                    raise ValueError("文件在同步期间已修改，请重试")
                check_content(name, content)
                oid = git("hash-object", "-w", "--stdin", data=content).decode().strip()
                git("update-index", "--add", "--cacheinfo", "100644", oid, name)
            else:
                git("update-index", "--index-info", data=("0 " + "0" * 40 + "\t" + name + "\n").encode())
        if uploads:
            tree_id = git("write-tree").decode().strip()
            parent = ["-p", head] if head else []
            new = git("commit-tree", tree_id, *parent, "-m", "更新个人知识库").decode().strip()
            git("push", remote, new + ":" + ref)
            head = new
        if head and git("ls-remote", "--heads", remote, ref).split()[:1] != [head.encode()]:
            raise ValueError("远端版本已变化，请重新同步")
        for name, content in incoming.items():
            path = root / name
            _unlinked(path)
            current = blob_id(read_file(path)) if path.exists() else None
            if current != local.get(name):
                raise ValueError("同步期间有本地编辑，已保留修改，请重试")
            if content is None:
                path.unlink(missing_ok=True)
            else:
                atomic_write(path, content)
        if head:
            git("update-ref", "refs/workbench/synced", head)
        return head or "", tree(head)

