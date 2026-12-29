from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import unittest

from call_ledger import CallLedger
from benefits.calibration import calibrate, replay, shadow_rank
from benefits.outcomes import Attempt, Charge, Cohort, Outcome, join_run

DAY = datetime(2026, 1, 1, tzinfo=timezone.utc)
CHEAP = Cohort("fix", "codex", "small", "low", "mcp", "v1", "USD")
FAST = replace(CHEAP, model="large")


def sample(key, day=0, cohort=CHEAP, prices=(1,), status="accepted"):
    start = DAY + timedelta(days=day)
    calls = tuple(Attempt(f"{key}-{i}", phase, Charge("USD", price, "2.10"), inputs=100, cached=80, outputs=10)
                  for i, (phase, price) in enumerate(zip(("initial", "retry", "handoff", "rework", "review"), prices)))
    return Outcome(key, cohort, start, start + timedelta(seconds=len(calls)), status, calls)


def record(cid="c", outcome="completed", **metadata):
    return dict(id=cid, metadata=dict(dict(task_id="run:s", phase="implement", attempt=1,
                                          agent="codex", model="small", account_alias="private"), **metadata),
                result=dict(outcome=outcome, logical_call_id="shared", observations=[],
                            accounting=dict(billed=dict(unit="USD", amount="0.15"),
                                            price_estimate=dict(unit="USD", amount="0.10"),
                                            subscription=dict(unit="credits", amount="10"))))


def run(state="accepted"):
    return dict(run_id="run", state=state, created_at=DAY.isoformat(),
                updated_at=(DAY + timedelta(seconds=8)).isoformat(), title="private",
                stages=[dict(stage_id="s", state=state, call_id="c", prompt="private",
                             acceptance_receipt=dict(call_id="c", artifacts={"private": "private"}))])


class AcceptanceJoin(unittest.TestCase):
    def test_physical_id_and_native_failure_join(self):
        failed = record("before", "failed")
        failed["result"]["failover_attempts"] = [
            dict(outcome="blocked", host="ignored", model="ignored"),
            dict(outcome="quota_exhausted", failure_kind="quota_exhausted", host="codex", model="small")]
        skipped = record("reserved", "failed")
        skipped["result"]["observations"] = [
            dict(metric="requests", source="v6-executor", value=0, quality="actual")]
        ok = record(attempt=2)
        rows = [failed, ok, ok, skipped, record("foreign", task_id="run:other"), record("review", phase="review")]
        task = join_run(run(), rows, CHEAP, authorized=True)
        self.assertEqual([a.phase for a in task.calls], ["initial", "retry", "review"])
        self.assertEqual(task.calls[0].cause, "quota")
        self.assertEqual(task.total(), Decimal("0.45"))
        self.assertEqual(task.total("estimate"), Decimal("0.30"))
        self.assertFalse(task.first_pass)
        self.assertNotIn("private", repr(task))
        self.assertNotIn("private", json.dumps(calibrate([task], CHEAP, DAY + timedelta(days=2)), default=str))

    def test_failover_coverage_requires_all_physical_slots(self):
        current = record(attempt=2)
        current["result"]["failover_attempts"] = [
            dict(host="codex", model="small", outcome="timeout", failure_kind="timeout_or_unknown"),
            dict(host="codex", model="small", outcome="completed")]
        first = record("prior", "failed")
        wrong_route = record("other", "failed")
        wrong_route["result"]["logical_call_id"] = "unrelated"
        for rows in ([current], [current, current], [current, wrong_route],
                     [current, record("other", phase="review")], [current, record("prior", model="other")],
                     [current, first, record("extra", "failed")]):
            task = join_run(run(), rows, CHEAP, authorized=True)
            self.assertFalse(task.complete)
            self.assertIsNone(task.total())
            self.assertIsNone(task.total("estimate"))
            self.assertEqual(task.calls[0].charge.actual, Decimal("0.15"))
        complete = join_run(run(), [current, first, first], CHEAP, authorized=True)
        self.assertTrue(complete.complete)
        self.assertEqual(complete.total(), Decimal("0.30"))

    def test_stage_chain_and_attempt_gaps(self):
        data = run()
        data["stages"][0]["failover_attempts"] = [
            dict(host="codex", model="small", outcome="failed"),
            dict(host="codex", model="small", outcome="completed")]
        self.assertFalse(join_run(data, [record()], CHEAP, authorized=True).complete)
        self.assertFalse(join_run(run(), [record(attempt=3)], CHEAP, authorized=True).complete)
        self.assertTrue(join_run(data, [record("prior", "failed"), record(attempt=2)],
                                 CHEAP, authorized=True).complete)

    def test_receipt_required_and_history_coverage(self):
        with self.assertRaises(PermissionError):
            join_run(run(), [record()], CHEAP)
        data = run()
        stage = data["stages"][0]
        stage["attempt_history"] = [dict(state="rejected", call_id="old")]
        stage["attempt"] = 2
        task = join_run(data, [record()], CHEAP, authorized=True)
        self.assertIsNone(task.total())
        self.assertEqual(task.calls[0].phase, "rework")
        stage["acceptance_receipt"]["call_id"] = "old"
        self.assertEqual(join_run(data, [record()], CHEAP, authorized=True).status, "pending")
        self.assertEqual(join_run(run("submitted"), [record()], CHEAP, authorized=True).status, "pending")

    def test_failure_separation(self):
        tasks = []
        for i, (cause, status) in enumerate(zip(
                ("connection", "tool", "capability", "cancelled"), ("failed", "failed", "rejected", "cancelled"))):
            cid = str(i)
            data = run(status)
            data["stages"][0]["call_id"] = cid
            t = join_run(data, [record(cid, "failed")], CHEAP, causes={cid: cause}, authorized=True)
            tasks.append(replace(t, task_id=cid))
        stats = calibrate(tasks + [sample("pending", status="pending")], CHEAP, DAY + timedelta(days=1))
        self.assertEqual(stats["reviewed"], 1)
        self.assertEqual(stats["final_rate"], 0)
        self.assertEqual(stats["failures"], dict(connection=1, tool=1, capability=1, cancelled=1))

    def test_decoded_v6_resume_baseline(self):
        row = record()
        row["result"]["observations"] = [
            dict(metric=k, source="codex-native", quality="actual", value=v)
            for k, v in dict(input_tokens=90, output_tokens=40, cache_read_tokens=30).items()]
        del row["result"]["accounting"]
        decoded = CallLedger._decode_row(dict(id="c", metadata=json.dumps(row["metadata"]), review=None,
            result=json.dumps(row["result"]), resume_baseline=json.dumps(
                dict(input_tokens=70, output_tokens=30, cache_read_tokens=20))))
        t = join_run(run(), [decoded], CHEAP, authorized=True)
        self.assertEqual((t.calls[0].inputs, t.calls[0].outputs, t.calls[0].cached), (20, 10, 10))
        self.assertIsNone(t.total())

    def test_conflicts_and_mixed_units(self):
        row = record()
        other = record()
        other["result"]["accounting"]["billed"]["unit"] = "EUR"
        self.assertIsNone(join_run(run(), [other], CHEAP, authorized=True).total())
        with self.assertRaises(ValueError):
            join_run(run(), [row, other], CHEAP, authorized=True)
        with self.assertRaises(ValueError):
            join_run(run(), [row], CHEAP, {"c": Charge("EUR", 1)}, authorized=True)


class Replay(unittest.TestCase):
    def setUp(self):
        self.cut = DAY + timedelta(days=4)
        self.rows = [sample("cheap"+str(i), i, prices=(1, 1, 1, 3, 1)) for i in range(3)]
        self.rows += [sample("fast"+str(i), i, FAST, (4,)) for i in range(3)]

    def test_rework_vs_one_shot(self):
        cohorts = {(c.host, c.model, c.effort): c for c in (CHEAP, FAST)}
        choices = [dict(host=h, model=m, effort=e, eligible=True) for h, m, e in cohorts]
        choices.append(dict(eligible=False))
        ranked = shadow_rank(dict(candidates=choices), self.rows, cohorts, self.cut, min_final_rate=0.4)
        self.assertEqual(ranked["selection"][1], "large")
        cheap, fast = ranked["reports"]
        self.assertEqual((cheap["first_pass_rate"], cheap["final_rate"], cheap["rework_rate"]), (0, 1, 1))
        self.assertEqual((cheap["retries"], cheap["reworks"], cheap["mean_ms"]), (3, 3, 5000))
        self.assertEqual((cheap["expected_cost"], fast["expected_cost"], fast["first_pass_rate"]), (7, 4, 1))
        self.assertLess(fast["final_95"][0], 1)
        self.assertEqual(shadow_rank(dict(candidates=choices), self.rows, cohorts, self.cut,
                                     min_final_rate=0.99)["mode"], "capability_rules")

    def test_holdout_and_no_future_information(self):
        rows = self.rows + [sample("old", -100), sample("future", 9), sample("next", 4, prices=(9,)),
                            sample("last", 5, prices=(4,)), sample("unknown", 6, prices=(None,)),
                            replace(sample("cross", 3), end=self.cut + timedelta(seconds=1))]
        r = replay(rows + [rows[0]], CHEAP, self.cut, DAY + timedelta(days=8))
        self.assertEqual(r["training"]["sample"], 3)
        self.assertEqual((r["held_out"], r["scored"], r["mae"], r["bias"]), (3, 2, Decimal("2.5"), Decimal("0.5")))

    def test_sparse_missing_and_version_fallback(self):
        for cohort in (CHEAP, replace(CHEAP, version="v2"), replace(CHEAP, version=None),
                       replace(CHEAP, tools="none")):
            rows = self.rows[:1] if cohort == CHEAP else self.rows
            self.assertEqual(calibrate(rows, cohort, self.cut)["mode"], "capability_rules")
        rows = self.rows + [sample("missing", prices=(None,))]
        self.assertEqual(calibrate(rows, CHEAP, self.cut)["fallback"], "incomplete_cost")
        with self.assertRaises(ValueError):
            calibrate(rows, CHEAP, self.cut, minimum=1)
        with self.assertRaises(ValueError):
            calibrate(rows + [replace(rows[0], task_id="other")], CHEAP, self.cut)


if __name__ == "__main__":
    unittest.main()
