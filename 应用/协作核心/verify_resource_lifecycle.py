"""Exercise V6 project selection and persistence with disposable directories only."""
import argparse
import gc
import json
from pathlib import Path
import statistics
import tempfile
import threading
import time
from unittest.mock import patch
import weakref

from v6_server import WorkbenchService
from workbench_resources import ResourceMonitor


def memory_summary(samples):
    # macOS reports RSS but does not supply private memory. A missing sample
    # also makes the peak for the full run unknown.
    return dict(initial_mb=samples[0], peak_mb=None if None in samples else max(samples),
                final_mb=samples[-1])


def verify(count, cycles, seconds, pause, baseline=False):
    with tempfile.TemporaryDirectory(prefix="v6-life-") as tmp, \
            patch("workspace_hub.import_desktop_projects", new=lambda *_: None), \
            patch("project_setup.setup", new=lambda *_: {}), \
            patch("v6_server.recover_stage_context", new=lambda *_: None):
        root = Path(tmp).resolve()
        projects = [root / f"p{i}" for i in range(count)]
        home = root / "home"
        for project in [home, *projects]:
            project.mkdir()
        svc = WorkbenchService(home, hosts_override={}, sessions_root=root / "sessions")
        monitor = getattr(svc, "resource_monitor", None) or ResourceMonitor()
        started = time.monotonic()
        durations, refs, sample = [], {}, []
        n = peak = 0
        try:
            while n < cycles * count or time.monotonic() - started < seconds:
                if n and pause:
                    time.sleep(pause)
                i = n % count
                path = projects[i]
                t = time.monotonic()
                svc.dispatch("POST", "projects/select", {}, dict(path=str(path)))
                durations.append(round((time.monotonic() - t)*1000, 2))
                store = svc.context()["store"]
                if n < count:
                    store.set_value("life_marker", i)
                assert store.get_value("life_marker") == i, "marker lost"
                refs[i] = weakref.ref(store)
                del store
                svc.dispatch("GET", "memory", dict(view="list"), {})
                n += 1
                peak = max(peak, len(svc.projects))
                if not baseline:
                    assert len(svc.projects) <= 2 + svc.cache_status()["limit"], svc.cache_status()
                if n % count == 0:
                    gc.collect()
                    current = monitor.snapshot()["groups"]["host"]["private_mb"]
                    sample.append(current)
                    report = dict(switches=n, elapsed=round(time.monotonic()-started, 2),
                                  peak_cached=peak, cached=len(svc.projects),
                                  reclaimed=0 if baseline else svc.cache_status()["reclaimed_total"],
                                  alive=sum(r() is not None for r in refs.values()),
                                  threads=threading.active_count(), private_mb=current,
                                  p50_ms=statistics.median(durations),
                                  p95_ms=sorted(durations)[int(.95*(len(durations)-1))])
                    print(json.dumps(report), flush=True)
                    if not baseline:
                        assert report["alive"] <= 1 + svc.cache_status()["limit"], report
                    durations.clear()
            if not baseline:
                result = svc.dispatch("POST", "machine/reclaim", {}, {})
                assert len(svc.projects) == 2, result
                assert svc.context()["store"].get_value("life_marker") == i
            print(json.dumps(dict(done=True, switches=n, elapsed=round(time.monotonic()-started, 2),
                                  cached=len(svc.projects), samples=len(sample),
                                  **memory_summary(sample))), flush=True)
        finally:
            svc.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--cycles", type=int, default=4)
    parser.add_argument("--seconds", type=int, default=0)
    parser.add_argument("--pause", type=float, default=0)
    parser.add_argument("--baseline", action="store_true")
    verify(**vars(parser.parse_args()))
