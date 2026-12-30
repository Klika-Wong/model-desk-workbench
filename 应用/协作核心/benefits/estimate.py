"""Aggregate project calls and compare the nearest eligible native sessions."""
from bisect import insort
from collections import Counter
from datetime import datetime
import json
from statistics import median

from .ledger import record_total, summarize_calls
from .matching import MAX_SAMPLES, MIN_SAMPLES, PREFIX, score, signature


def historical_samples(db, state, scope, config, efforts, cutoff):
    matches = []
    if not cutoff or len(config) != 1 or not scope:
        return []
    scope = dict(scope, words=frozenset(scope["words"]))
    profiles = state.execute("SELECT key,data FROM v6_kv WHERE key GLOB ?", (PREFIX + "*",))
    for key, body in profiles:
        p = json.loads(body)
        if p.get("exclude") or not p.get("scope") or not p.get("end"):
            continue
        try:
            end = datetime.fromisoformat(p["end"].replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            continue
        if not end.tzinfo or end >= cutoff:
            continue
        if (p["agent"], p.get("model")) not in config:
            continue
        if p.get("effort") and efforts and efforts != {p["effort"]}:
            continue
        rank = score(scope, p["scope"])
        order = (-rank, key)
        if rank < 0.50 or (len(matches) == MAX_SAMPLES and order >= matches[-1][0]):
            continue
        sid = p["sid"]
        if state.execute("SELECT 1 FROM v6_kv WHERE key=? OR (key GLOB 'agy_session:*' AND data=?) LIMIT 1",
                         ("native_owner:" + sid, json.dumps(sid))).fetchone():
            continue
        insort(matches, (order, p), key=lambda match: match[0])
        if len(matches) > MAX_SAMPLES:
            matches.pop()
    samples = []
    for (negative_rank, _), p in matches:
        rows = db.execute("""SELECT result,additional_native_usage,resume_baseline
            FROM dialogue_measured_calls WHERE json_extract(metadata,'$.task_id')=?
            AND json_extract(metadata,'$.record_origin')=?""",
            ("native:" + p["sid"], p["agent"] + "-native-jsonl"))
        samples.append(dict(session=p["sid"], similarity=round(-negative_rank, 2),
                            tokens=record_total(rows) if p.get("metered", True) else None,
                            decision=p.get("decision")))
    return samples


def estimate(store, run_id, *, connector=False):
    if connector:
        task = store.ledger.exchange.get(run_id)
        spec = task["body"]
        scope = signature(spec["goal"])
        stages = []
        stage_count = len(spec["acceptance"])
        accepted = stage_count if task["state"] == "accepted" else 0
        decision = 100 if task["state"] == "accepted" else None
        cutoff = None
        eligible_for_saving = False  # Connector participants can also work outside the ledger.
    else:
        run = store.get_run(run_id)
        stages = run["stages"]
        scope = signature(stages[0]["prompt"] if len(stages) == 1 else run["title"])
        counts = Counter(s["state"] for s in stages)
        stage_count, accepted = len(stages), counts["accepted"]
        decision = 100 if accepted == stage_count else 0 if stage_count == 1 and counts["rejected"] else None
        cutoff = datetime.fromisoformat(run["created_at"])
        eligible_for_saving = run["state"] == "accepted"
    with store.connect() as state, store.ledger.exchange.connect() as db:
        db.execute("BEGIN")
        state.execute("BEGIN")
        pending_turns = turn_count = 0
        if connector:
            turn_count, pending_turns = db.execute("""SELECT count(*), coalesce(sum(NOT EXISTS
                (SELECT 1 FROM agy_turn_calls l WHERE l.turn_id=t.id)),0)
                FROM agy_turns t WHERE t.task_id=?""", (run_id,)).fetchone()
        from benefits.costs import view
        costs = view(db, run_id, connector)
        by_model, tokens, earliest = summarize_calls(db, run_id, stages, connector)
        if connector:
            cutoff = earliest
        config = {(s["host"], s["model"]) for s in stages}
        config.update((g["host"], g["model"]) for g in by_model)
        efforts = {s.get("effort") for s in stages}
        samples = historical_samples(db, state, scope, config, efforts, cutoff)
    totals = [s["tokens"] for s in samples if s["tokens"] is not None]
    decisions = [s["decision"] for s in samples if s["decision"] is not None]
    baseline = median(totals) if len(totals) >= MIN_SAMPLES else None
    saving = None
    if baseline and tokens is not None and eligible_for_saving:
        saving = round(100 * (baseline - tokens) / baseline, 1)
    from benefits.forecast import insight
    return dict(costs=costs, insight={} if connector else insight(store, run), tokens=tokens, calls=sum(g["calls"] for g in by_model), by_model=by_model, accepted=accepted, stages=stage_count, partial=connector,
                turn_count=turn_count, pending_turns=pending_turns, samples=samples, minimum=MIN_SAMPLES, baseline=baseline,
                token_range=[min(totals), max(totals)] if totals else None, saving=saving,
                completion_delta=decision - median(decisions) if decision is not None and len(decisions) >= MIN_SAMPLES else None)
