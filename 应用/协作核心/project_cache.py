"""Advisory LRU for idle desktop contexts. Never stop a process or prune storage."""
from collections import Counter
from contextlib import ExitStack, contextmanager
from itertools import count
import sqlite3
import threading
import time


class ProjectLease(set):
    # A cancelled ASGI request may leave a worker completing its lookup.
    released = False


class ProjectCache:
    def _init_cache(self):
        self._pins = Counter()
        self._access = {}
        self._sequence = count()  # Windows may report the same clock tick for multiple requests.
        self._operations = threading.local()
        self._sweep = threading.Lock()
        self._reclaimed = 0
        self._limits = (3, 900)
        self._external = set()
        self._evicted = {}  # Bounded path hints only, no retained project objects.

    def _touch(self, key, lease=None):
        # Called under service.lock, atomically with the cache lookup.
        self._access[key] = (time.monotonic(), next(self._sequence))
        if lease is None:
            lease = getattr(self._operations, "lease", None)
        if lease is not None and not lease.released and key not in lease:
            lease.add(key)
            self._pins[key] += 1
        return self.projects[key]

    def _release(self, lease):
        with self.lock:
            lease.released = True
            for key in lease:
                self._pins[key] -= 1
                if not self._pins[key]:
                    del self._pins[key]
                self._access[key] = (time.monotonic(), next(self._sequence))
            lease.clear()

    @contextmanager
    def _operation(self):
        previous = getattr(self._operations, "lease", None)
        self._operations.lease = lease = ProjectLease()
        try:
            yield
        finally:
            self._operations.lease = previous
            # This lease is thread-local and no longer reachable by _touch.
            # A project-independent route has no pins to release. Avoid waiting
            # on a concurrent project open. Explicit SSE leases still use the
            # locked _release path even when empty, including cancellation.
            if lease:
                self._release(lease)
            else:
                lease.released = True

    def _protected(self, key, ctx):
        # Called with service.lock. Never wait on a worker that may need it.
        if (key in (str(self.root), str(self.active_project)) or self._pins[key]
                or any(row.get("project") == key and not row.get("ended")
                       for row in self.dialogue_activity.values())):
            return True
        chat, term, runs, bus, store = (ctx[k] for k in ("agy", "terminal", "runs", "bus", "store"))
        with ExitStack() as locks:
            for lock in (chat.lock, term.lock, runs._cancel_lock, bus.lock, store._probe_lock):
                if not lock.acquire(blocking=False):
                    return True
                locks.callback(lock.release)
            # After ACP transport loss, read() leaves the dead process, old session ID
            # and uncallable RPC callbacks attached. The binding itself is durable.
            disconnected = (chat.state["phase"] == "error" and chat.proc is not None
                            and chat.proc.poll() is not None)
            if (chat.state["phase"] not in ("offline", "error")
                    or (not disconnected and (chat.session or chat.proc is not None or chat.pending))
                    or chat.state["permissions"] or chat.grant or chat.read_grant or chat.project_token
                    or chat.file_reads or chat.dialogue_turn or chat._pending_tools
                    or (chat.activity and not chat.activity.get("ended"))
                    or chat.retry_at > time.monotonic()):
                return True
            if (runs.activity or runs.cancel_events or any(t.is_alive() for t in runs.threads.values())
                    or (runs._cancel_watcher and runs._cancel_watcher.is_alive())):
                return True
            if any((s.get("thread") and s["thread"].is_alive())
                   or (s.get("proc") is not None and s["proc"].poll() is None)
                   or (s.get("cwd") and s["cwd"] != str(term.project))
                   for s in term.sessions.values()):
                return True
            return bool(bus.clients or (store._probe is not None and not store._probe.done()))

    def cache_status(self):
        with self.lock:
            protected = sum(key in self._external or self._protected(key, ctx)
                            for key, ctx in self.projects.items())
            return dict(cached=len(self.projects), protected=protected, idle=len(self.projects)-protected,
                        limit=self._limits[0], idle_seconds=self._limits[1],
                        reclaimed=0, reclaimed_total=self._reclaimed)

    def reclaim_idle(self, *, max_idle=3, idle_seconds=900):
        """Drop oldest idle contexts beyond the allowance, plus any expired ones."""
        if max_idle < 0 or idle_seconds < 0:
            raise ValueError("缓存上限和保留时间不能为负数")
        if not self._sweep.acquire(blocking=False):
            return self.cache_status()
        try:
            with self.lock:
                self._limits = (max_idle, idle_seconds)
                candidates = sorted(((self._access[key], key, ctx) for key, ctx in self.projects.items()
                                     if not self._protected(key, ctx)), reverse=True)
            cutoff = time.monotonic() - idle_seconds
            retained = reclaimed = 0
            for stamp, key, ctx in candidates:
                if stamp[0] > cutoff and retained < max_idle and key not in self._external:
                    retained += 1
                    continue
                # Another process may own a run. Check without holding either service lock.
                try:
                    active = bool(ctx["store"].active_run_ids(timeout=0))
                except (sqlite3.Error, OSError, RuntimeError, ValueError):
                    active = True
                with self.project_lock, self.lock:
                    if self._shutdown_done or self._desktop_exiting:
                        break
                    if self.projects.get(key) is not ctx or self._access[key] != stamp:
                        continue
                    if active:
                        self._external.add(key)
                        continue
                    self._external.discard(key)
                    if self._protected(key, ctx):
                        continue
                    if stamp[0] > cutoff and retained < max_idle:
                        retained += 1
                        continue
                    del self.projects[key], self._access[key]
                    self._evicted.pop(key, None)
                    self._evicted[key] = None
                    if len(self._evicted) > 128:
                        del self._evicted[next(iter(self._evicted))]
                    self._reclaimed += 1
                    reclaimed += 1
            return dict(self.cache_status(), reclaimed=reclaimed)
        finally:
            self._sweep.release()
