"""Desktop-only single-operation bindings. No session discovery or persisted grants."""
from contextlib import contextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
import threading
import time

from native_sessions import Host, Target, handle, identifier, valid_reply


@contextmanager
def app_server():
    from codex_cli import executable
    from codex_warm import Worker
    from harness_keys import isolate_environment
    exe = executable()
    if not exe or not Path(exe).is_absolute():
        raise NotImplementedError
    # Never launch a project-supplied command or use the project as the server cwd.
    worker = Worker(None, [exe, "app-server", "--listen", "stdio://"],
                    Path.home(), isolate_environment(os.environ))
    try:
        worker.deadline = time.monotonic() + 25
        worker.cancel = threading.Event()
        worker.rpc("initialize", {"clientInfo": {"name": "personal_workbench", "version": "1.0"},
                                  "capabilities": {"experimentalApi": True}})
        worker.write({"method": "initialized", "params": {}})
        yield worker.rpc
    finally:
        worker.close()


def _authorize(target, action):
    def allowed(other, op):
        return ((other == target and op == action)
                or (action == "read" and op == "check" and target.source == "codex"
                    and not target.archived and other == replace(target, archived=True)))
    return allowed


def _snapshot(target, action, raw):
    """A user-selected export proves only its reported snapshot, never live membership."""
    if len(raw) > 1024 * 1024:
        raise ValueError("receipt_too_large")
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate_field")
        return obj
    page = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    if not valid_reply(page) or page.get("archived") is not target.archived:
        raise ValueError("scope_changed")
    return Host(_authorize(target, action), archive_lookup=lambda t: [page],
                archive_turns=lambda t, start, limit: page)


def perform(store, request, receipt=None, *, connected=None):
    """Called by a local Qt confirmation only. Never publish a grant to the HTTP service."""
    source = request["source"]
    action = request["action"]
    target = Target(str(store.project), source, request["session"], request.get("group", ""),
                    request.get("task", ""), request.get("archived", False))
    if (not identifier(target.session) or request.get("project") != target.project
            or type(target.archived) is not bool or action not in ("sync", "read", "check")):
        raise ValueError("invalid_request")
    if receipt is not None:
        if source == "codex" or action == "sync":
            raise ValueError("unsupported_receipt")
        host = _snapshot(target, action, receipt)
        return dict(handle(store, host, request), evidence="snapshot")
    if connected is not None:
        return handle(store, connected, request)
    if source != "codex":
        return handle(store, None, request)
    try:
        with app_server() as rpc:
            return handle(store, Host(_authorize(target, action), codex_rpc=rpc), request)
    except NotImplementedError:
        return dict(project=target.project, api="unsupported")
    except (ValueError, OSError, RuntimeError):
        return dict(project=target.project, api="unknown", reason="not_verified")
