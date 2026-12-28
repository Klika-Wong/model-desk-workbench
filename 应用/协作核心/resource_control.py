"""V6 desktop resource control. Sampling never signals or stops a process."""
import logging
from task_process import live_executor_pids


class ResourceControl:
    def cache_policy(self):
        profile = self.resource_monitor.policy()["profile"]
        count, ttl = {"balanced": (3, 900), "economy": (1, 300), "constrained": (0, 0)}[profile]
        return dict(max_idle=count, idle_seconds=ttl)

    def maintain_resources(self, stop):
        while not stop.wait(30):
            try:
                with self.lock:
                    if self._shutdown_done:
                        return
                    if len(self.projects) <= len({self.root, self.active_project}):
                        continue
                self.reclaim_idle(**self.cache_policy())
            except Exception as error:
                logging.warning("Project cache maintenance skipped (%s)", type(error).__name__)

    def _cache_view(self, status):
        policy = self.cache_policy()
        return dict(total=status["cached"], protected=status["protected"], idle=status["idle"],
                    reclaimed=status["reclaimed_total"], limit=policy["max_idle"],
                    ttl_seconds=policy["idle_seconds"])

    def release_idle(self, data):
        if data != {}:
            raise ValueError("仅支持释放安全闲置的项目缓存")
        result = self.reclaim_idle(max_idle=0, idle_seconds=0)
        return dict(reclaimed=result["reclaimed"], cache=self._cache_view(result))

    def resource_snapshot(self):
        with self.lock:
            contexts = list(self.projects.values())
        pids = live_executor_pids()
        for ctx in contexts:
            for key in ("agy", "terminal"):
                owner = ctx[key]
                if not owner.lock.acquire(blocking=False):
                    continue
                try:
                    processes = ([owner.proc] if key == "agy" else
                                 [s.get("proc") for s in owner.sessions.values()])
                    for proc in processes:
                        if proc is not None and getattr(proc, "pid", None) and proc.poll() is None:
                            pids.add(proc.pid)
                finally:
                    owner.lock.release()
        self.resource_monitor.set_executor_pids(pids)
        return dict(self.resource_monitor.snapshot(), cache=self._cache_view(self.cache_status()))
