"""Synthetic comparison of task estimates and native index discovery. No inference."""
from __future__ import annotations

from hashlib import sha256
from contextlib import closing
import gc
import json
from pathlib import Path
import sqlite3
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
import tracemalloc

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "应用/协作核心"))
from task_benefit import PREFIX, estimate, signature
from v6_collector import NativeCollector
from v6_store import V6Store


def measure(name, function):
    reference = function()
    durations = []
    for _ in range(5):
        start = perf_counter()
        assert function() == reference
        durations.append((perf_counter() - start) * 1000)
    gc.collect()
    tracemalloc.start()
    try:
        result = function()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert result == reference
    digest = sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()[:16]
    print(f"{name} median_ms={median(durations):.2f} python_peak_mib={peak / 2**20:.3f} digest={digest}", flush=True)


def benchmark(root):
    project = root / "project"
    project.mkdir()
    store = V6Store(project)
    prompt = "评审两张截图中的导航和布局"
    rid = store.create_run(dict(stages=[dict(host="codex", model="fixture", prompt=prompt)]))["run_id"]
    count, candidates = 5000, 2500
    observations = [dict(metric=k, value=v, quality="actual", source="fixture")
                    for k, v in (("input_tokens", 8), ("output_tokens", 2), ("requests", 1))]
    result = json.dumps(dict(observations=observations))
    def row(i, task, origin):
        meta = dict(task_id=task, model="fixture", agent="codex", record_origin=origin)
        return (i, json.dumps(meta), "2024-01-01T00:00:00Z", result)
    sql = "INSERT INTO call_records(id,metadata,recorded_at,result) VALUES (?,?,?,?)"
    with store.ledger.exchange.connect() as db:
        db.executemany(sql, (row(f"run{i}", rid + ":s1", "instrumented") for i in range(count)))
        db.executemany(sql, (row(f"history{i}", f"native:s{i:05}", "codex-native-jsonl") for i in range(candidates)))
    profile = dict(scope=signature(prompt), agent="codex", model="fixture", end="2024-01-01T00:00:00Z")
    with store.connect(write=True) as db:
        db.executemany("INSERT INTO v6_kv VALUES(?,?)", (
            (PREFIX + f"codex:s{i:05}", json.dumps(dict(profile, sid=f"s{i:05}"))) for i in range(candidates)))
    measure("estimate", lambda: estimate(store, rid))

    collector = NativeCollector(store)
    collector.google_root = root / "native"
    for folder in ("antigravity-cli", "antigravity"):
        directory = collector.google_root / folder
        directory.mkdir(parents=True)
        with closing(sqlite3.connect(directory / "conversation_summaries.db")) as db, db:
            db.execute("CREATE TABLE conversation_summaries(conversation_id TEXT PRIMARY KEY,workspace_uris TEXT)")
            db.executemany("INSERT INTO conversation_summaries VALUES(?,?)", (
                (f"s{i:05}", json.dumps([project.as_uri() if i < 10 else "file:///other"]))
                for i in range(12000)))
    def discover():
        paths, ambiguous, indexes = collector._agy_sources()
        return sorted((sid, path.relative_to(collector.google_root).as_posix()) for sid, path in paths.items()), sorted(ambiguous), indexes
    measure("native_indexes", discover)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        benchmark(Path(tmp))
