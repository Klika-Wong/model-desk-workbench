"""Serialize project model configuration writers, including compatibility clients."""
from contextlib import ExitStack, closing, contextmanager
import errno
from functools import wraps
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from uuid import uuid4

from memory_flow import _unlinked


_held = threading.local()


class PoolBusy(ValueError):
    pass


def atomic_text(path, text):
    temp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def check_db(path):
    for file in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        _unlinked(file)
        try:
            links = file.stat().st_nlink
        except FileNotFoundError:
            continue  # SQLite removes idle WAL and shared-memory files.
        if links > 1:
            raise ValueError("拒绝硬链接存储")


def recover_projection(project):
    path = project / ".workbench-connector" / "v6_workbench.sqlite3"
    if not path.exists():
        return
    check_db(path)
    with closing(sqlite3.connect(path, timeout=30)) as db, db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='v6_kv'").fetchone():
            return
        row = db.execute("SELECT data FROM v6_kv WHERE key='pool_undo'").fetchone()
        if row:
            for name, text in json.loads(row[0]).items():
                if name not in ("models.json", "model_pool.json", "workflow.json"):
                    raise ValueError("模型池恢复记录的文件名无效")
                target = project / ".workbench" / name
                _unlinked(target)
                if text is None:
                    target.unlink(missing_ok=True)
                else:
                    atomic_text(target, text)
            db.execute("DELETE FROM v6_kv WHERE key='pool_undo'")


@contextmanager
def pool_guard(project, *, wait=True):
    held = getattr(_held, "projects", None)
    if held is None:
        held = _held.projects = set()
    if project in held:
        yield
        return
    shared = project / ".workbench" / "v6_pool.lock"
    _unlinked(shared)
    shared.parent.mkdir(exist_ok=True)
    deadline = time.monotonic() + 30
    with ExitStack() as locks:
        locks.enter_context(_byte_lock(shared, wait, deadline))
        # Keep coordinating with earlier V6 processes without creating V6 storage
        # for a standalone compatibility client or a denied legacy dispatch.
        previous = project / ".workbench-connector" / "v6_pool.lock"
        if previous.parent.exists():
            locks.enter_context(_byte_lock(previous, wait, deadline))
        held.add(project)
        try:
            recover_projection(project)
            yield
        finally:
            held.remove(project)


@contextmanager
def _byte_lock(path, wait, deadline):
    _unlinked(path)
    with path.open("a+b") as handle:
        handle.seek(0)
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if not wait or time.monotonic() >= deadline:
                    raise PoolBusy("模型池正在更新，请稍后重试") from exc
                time.sleep(.025)
        yield  # Closing the handle also releases the lock on process exit.


def pool_writer(method):
    @wraps(method)
    def write(self, *args, **kwargs):
        with pool_guard(self.project):
            return method(self, *args, **kwargs)
    return write
