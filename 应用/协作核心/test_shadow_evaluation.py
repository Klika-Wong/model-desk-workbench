from dataclasses import replace
from decimal import Decimal
import json
from unittest import TestCase, main
from unittest.mock import patch

from benefits.evaluation import Case, ShadowPolicies, Targets, aggregate, compare_batch, export_report
from benefits.trials import TrialBudget
from test_shadow_calibration import CHEAP, FAST, sample

TARGETS = Targets(3000, 0.9, 0.9, 0.7)


def case(key, index=1, *, expensive=False, lane="production", **kwargs):
    controls = (format(index, "064x"), "a"*64, "b"*64, "c"*64)
    return Case(sample(key, **kwargs), controls, True, expensive, lane)


def batch():
    old = [case("old"+str(i), i, expensive=True, cohort=FAST, prices=(3, 2)) for i in range(3)]
    new = [case("new"+str(i), i, prices=(2,)) for i in range(3)]
    return old, new


def example():
    """Synthetic export for the optional V6 local file reader."""
    return export_report(compare_batch("continuation", *batch(), TARGETS,
                         evaluation=[case("testing", lane="evaluation")], budget="2.5"))


class Evaluation(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "subprocess.Popen"):
            self.enterContext(patch(method, side_effect=AssertionError("offline only")))
        self.old, self.new = batch()

    def test_primary_metric_known_failed_cost_and_dedup(self):
        rows = [case("ok", prices=(2, 1)), case("bad", status="rejected", prices=(4,)),
                case("failed", status="failed", prices=(2,))]
        stats = aggregate(rows + rows)["production", "fix", "USD"]
        self.assertEqual((stats["tasks"], stats["accepted"], stats["per_accepted"]), (3, 1, 9))
        self.assertEqual((stats["failed_spend"], stats["phases"]["retry"]), (6, 1))
        self.assertEqual(stats["estimate"], Decimal("8.40"))
        self.assertEqual((stats["inputs"], stats["outputs"], stats["uncached"], stats["hit_rate"]),
                         (400, 40, 80, 0.8))
        self.assertEqual(stats["elapsed_ms"], 4000)
        zero = aggregate(rows[1:])["production", "fix", "USD"]
        self.assertIsNone(zero["per_accepted"])
        self.assertEqual(zero["failed_spend"], 6)

    def test_failed_attempts_even_in_accepted_tasks(self):
        row = case("retry", prices=(2, 1, 2, 1, 2))
        first, *rest = row.task.calls
        changed = replace(row, task=replace(row.task, calls=(replace(first, cause="connection"), *rest)))
        data = aggregate([changed])["production", "fix", "USD"]
        self.assertEqual((data["per_accepted"], data["failed_spend"]), (8, 2))
        self.assertEqual(data["failures"], {"connection": 1})
        self.assertEqual((data["phases"]["handoff"], data["phases"]["review"], data["rework_rate"]), (2, 2, 1))
        self.assertEqual((data["first_pass"], data["quality"]), (0, 1))

    def test_isolated_categories_currencies_and_unknowns(self):
        other = case("other", cohort=replace(CHEAP, kind="review"))
        task = sample("euro")
        eur = replace(other, task=replace(task, cohort=replace(CHEAP, currency="EUR"),
                                          calls=(replace(task.calls[0], charge=replace(task.calls[0].charge,
                                                                                       currency="EUR")),)))
        buckets = aggregate([other, eur, case("test", lane="evaluation"), case("mixed", prices=(1, None))])
        self.assertEqual(len(buckets), 4)
        group = buckets["production", "fix", "USD"]
        self.assertEqual((group["known_billed"], group["unknown_bills"]), (1, 1))
        self.assertIsNone(group["actual"])
        self.assertIsNone(group["per_accepted"])

    def test_synthetic_report_is_aggregate_only(self):
        data = json.loads(example())
        self.assertTrue(data["eligible"])
        self.assertEqual(data["mode"], "shadow")
        self.assertEqual(data["before"]["expensive_simple"], 1)
        self.assertEqual(data["after"]["expensive_simple"], 0)
        self.assertEqual(data["after"]["actual"], "6")
        self.assertEqual(data["evaluation"], dict(tasks=1, budget="2.5", spent="1"))
        self.assertNotIn("old0", example())
        self.assertNotIn("a"*64, example())

    def test_matching_and_cross_arm_ownership(self):
        bad = replace(self.new[0], controls=("f"*64,)*4)
        for rows in [self.old, [bad, *self.new[1:]], self.new[1:],
                     [replace(self.new[0], simple=False), *self.new[1:]],
                     [replace(self.new[0], lane="evaluation"), *self.new[1:]]]:
            with self.assertRaises(ValueError):
                compare_batch("split", self.old, rows, TARGETS)
        with self.assertRaises(ValueError):
            compare_batch("split", self.old, self.new, TARGETS, evaluation=[self.old[0]])
        with self.assertRaises(ValueError):
            replace(self.old[0], controls=())

    def test_combined_gate_and_replay_budget(self):
        def rejected(expected, rows=None, targets=TARGETS, **kwargs):
            result = compare_batch("split", self.old, rows or self.new, targets, **kwargs)
            self.assertFalse(result["eligible"])
            self.assertFalse(result["checks"][expected])
        rejected("cost", [case("new"+str(i), i, prices=(6,)) for i in range(3)])
        rejected("cost", [case("new0", 0, prices=(None,)), *self.new[1:]])
        rejected("quality", [case("new0", 0, status="rejected"), *self.new[1:]])
        rejected("complete", [case("new0", 0, status="pending"), *self.new[1:]])
        rejected("cache", targets=replace(TARGETS, min_hit_rate=0.81))
        rejected("sample", targets=replace(TARGETS, min_tasks=4))
        rejected("latency", targets=replace(TARGETS, max_mean_ms=999))
        rejected("budget", evaluation=[case("test", lane="evaluation")], budget="0.25")
        rejected("budget", evaluation=[case("test", lane="evaluation", prices=(None,))], budget=2)

    def test_pending_test_bills_never_release_the_budget(self):
        pending = case("testing", lane="evaluation", status="pending")
        settled = case("done", lane="evaluation", prices=(2,))
        report = compare_batch("split", *batch(), TARGETS, evaluation=[pending], budget=2)
        self.assertFalse(report["eligible"])
        self.assertFalse(report["checks"]["budget"])
        self.assertIsNone(report["evaluation"]["spent"])
        self.assertEqual(report["evaluation"]["known_billed"], 1)
        mixed = compare_batch("split", *batch(), TARGETS, evaluation=[pending, settled], budget=10)
        self.assertEqual(mixed["evaluation"]["known_billed"], 3)
        self.assertEqual(mixed["evaluation"]["unsettled"], 1)
        self.assertFalse(mixed["eligible"])
        policies = ShadowPolicies()
        policies.preview("v1", "split", *batch(), TARGETS, evaluation=[pending], budget=2)
        self.assertIsNone(policies.current("split"))
        done = replace(pending, task=replace(pending.task, status="accepted"))
        self.assertTrue(compare_batch("split", *batch(), TARGETS, evaluation=[done], budget=2)["eligible"])

    def test_reload_misses_and_attributed_overhead(self):
        old = [case("old"+str(i), i, prices=(5,)) for i in range(3)]
        for i, phase in enumerate(("split", "handoff", "reload")):
            row = self.new[i]
            call = replace(row.task.calls[0], phase=phase, cached=50)
            self.new[i] = replace(row, task=replace(row.task, calls=(call,)))
        report = compare_batch("continuation", old, self.new, TARGETS)
        self.assertEqual(report["extra_uncached"], 90)
        self.assertEqual(report["after"]["phases"]["reload"], 2)
        self.assertFalse(report["eligible"])

    def test_independent_disable_and_rollback(self):
        policies = ShadowPolicies()
        for policy in ("recovery", "split"):
            self.assertIsNone(policies.current(policy))
            policies.preview("v1", policy, self.old, self.new, TARGETS)
        policies.preview("v2", "split", self.old, self.new, TARGETS)
        self.assertEqual(policies.rollback("split"), "v1")
        policies.disable("split")
        self.assertIsNone(policies.current("split"))
        self.assertEqual(policies.current("recovery"), "v1")
        policies.preview("v3", "split", self.old, self.new, replace(TARGETS, min_tasks=10))
        self.assertIsNone(policies.current("split"))
        self.assertEqual(policies.rollback("split"), "v1")


class TrialGuard(TestCase):
    def setUp(self):
        self.trials = TrialBudget("USD", 5, 2, 3000)
        self.row = case("trial", lane="evaluation", prices=(2,))

    def reserve(self, arm="before", **kwargs):
        args = dict(currency="USD", max_cost=3, elapsed_ms=1000, expected_max_ms=1000,
                    opted_in=True, authorized=True, ephemeral_verified=True)
        return self.trials.reserve(self.row.controls, arm, **(args | kwargs))

    def test_isolation_budget_and_duplicates(self):
        for check in ("opted_in", "authorized", "ephemeral_verified"):
            self.assertEqual(self.reserve(**{check: False}), "unverified_isolation_or_permission")
        self.assertEqual(self.reserve(max_cost=6), "cost_limit")
        self.assertEqual(self.reserve(currency="EUR"), "unverified_cost")
        self.assertEqual(self.reserve(expected_max_ms=2001), "trial_limit")
        self.assertEqual(self.reserve(), "reserved_offline")
        self.assertEqual(self.reserve(), "duplicate")
        self.assertEqual(self.reserve("after"), "await_receipt")
        self.assertEqual(self.trials.settle(replace(self.row, lane="production"), "before"), "await_receipt")
        pending = replace(self.row, task=replace(self.row.task, status="pending"))
        self.assertEqual(self.trials.settle(pending, "before"), "await_receipt")
        self.assertEqual(self.reserve("after"), "await_receipt")
        self.assertEqual(self.trials.settle(self.row, "before"), "recorded")
        self.assertEqual(self.reserve(), "duplicate")
        self.assertEqual(self.reserve("after", max_cost=4), "cost_limit")
        self.assertEqual(self.reserve("after"), "reserved_offline")
        self.assertEqual(self.trials.settle(self.row, "after"), "duplicate_receipt")

    def test_unknown_spend_holds_budget_and_overrun_freezes_trials(self):
        self.reserve(max_cost=1)
        self.assertEqual(self.trials.settle(case("t", prices=(None,), lane="evaluation"), "before"), "await_receipt")
        self.assertEqual(self.reserve("after"), "await_receipt")
        self.assertEqual(self.trials.settle(self.row, "before"), "bound_exceeded")
        self.assertEqual(self.reserve("after"), "cost_limit")


if __name__ == "__main__":
    main()
