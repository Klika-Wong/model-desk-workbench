"""Real entry points with isolated storage and deterministic executors."""
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import dispatch_control as dc
from model_pool import ModelPoolStore
from single_run import run_single
from test_quota_failover import card, pool_entry, write_cards
from test_shadow_router import snapshot, AT


LIMITS = dict(cost="2", max_attempt_cost="1", retries=1, elapsed_ms=300000,
              max_attempt_ms=1000, currency="USD")


def fixture(pool):
    raw = snapshot("routine_edit")
    for entry in raw["entries"]:
        entry.update(host="workbuddy")
        pool.upsert_entry(entry)
    checks = []
    for (key, effort), row in raw["checks"].items():
        checks.append(dict(row, id=key, effort=effort, sample=asdict(row["sample"]),
                           identity=dict(row["identity"], executor="workbuddy")))
    prices = [dict(raw["catalog"].snapshot("host", entry["native_model"], "api", AT),
                   host="workbuddy") for entry in raw["entries"]]
    return dict(as_of=AT, expires="2099-01-01T00:00:00Z", task=raw["task"], prices=prices,
                observations=[dict(o, executor="workbuddy") for o in raw["observations"]], checks=checks)


class DispatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        home = patch.object(Path, "home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)
        self.pool = ModelPoolStore(self.root)

    def control(self, **limits):
        dc.configure(self.root, dict(limits=dict(LIMITS, **limits)))
        return dc.Control(self.root, "fixture", "stage", self.pool)

    def test_single_direct_and_routed_shadow(self):
        write_cards(self.root, [card(name) for name in ("expensive", "budget", "slow")])
        dc.configure(self.root, dict(shadow=fixture(self.pool)))
        runner = Mock(return_value=dict(ok=True, output="private answer"))
        for switch, expected in [(True, "budget"), (False, "expensive")]:
            result = run_single(self.root, host="workbuddy", model="expensive", effort="medium",
                                prompt="private prompt", runner=runner, allow_failover=switch,
                                account_ref="fixture-alias")
            self.assertTrue(result["ok"], result.get("reason"))
            report = dc.report(self.root)[0]
            self.assertEqual(report["actual"]["model"], "expensive")
            self.assertEqual(report["shadow"]["recommended"]["model"], expected, report)
            for secret in ("private", "fixture-alias"):
                self.assertNotIn(secret, json.dumps(report))
        self.assertEqual(runner.call_count, 2)

    def test_real_failover_stops_before_second_attempt(self):
        write_cards(self.root, [card("m1"), card("m2")])
        for i in ("m1", "m2"):
            self.pool.upsert_entry(pool_entry(i, i))
        self.control(retries=0)
        runner = Mock(return_value=dict(ok=False, error="insufficient_quota", usage={"input_tokens": 9}))
        result = run_single(self.root, host="workbuddy", model="m1", prompt="offline",
                            runner=runner, allow_failover=True, account_ref="acct-1")
        self.assertFalse(result["ok"])
        self.assertEqual(runner.call_count, 1)
        self.assertIn("retry_limit", result["reason"])
        self.assertEqual(result["usage"]["input_tokens"], 9)
        self.assertEqual(dc.report(self.root)[0]["before"]["held"], "1")

    def test_v6_live_path(self):
        from test_v6_backend import stage, fake_runner, HOSTS, V6Store, RunManager
        store = V6Store(self.root, hosts_override=HOSTS)
        evidence = fixture(self.pool)
        dc.configure(self.root, dict(limits=dict(LIMITS, cost="1"), shadow=evidence))
        manager = RunManager(store, runner_override=fake_runner)
        self.addCleanup(manager.shutdown)
        run = manager.create(dict(stages=[stage(), stage("s2", "s1")], isolate_worktree=False))
        rid = run["run_id"]
        manager.wait(rid)
        first = dc.report(self.root)[0]
        self.assertEqual(first["task"], rid)
        self.assertEqual(first["actual"]["model"], "gpt-6-astra")
        self.assertEqual(first["shadow"]["recommended"]["model"], "budget")
        manager.verdict(rid, "s1", dict(action="accept"))
        manager.wait(rid)
        self.assertEqual(dc.report(self.root)[0]["next_check"], "cost_limit")
        self.assertEqual(len(store.ledger.export()["calls"]), 1)

    def test_v6_locked_choice(self):
        from test_v6_backend import stage, fake_runner, HOSTS, V6Store, RunManager
        store = V6Store(self.root, hosts_override=HOSTS)
        dc.configure(self.root, dict(shadow=fixture(self.pool)))
        manager = RunManager(store, runner_override=fake_runner)
        self.addCleanup(manager.shutdown)
        run = manager.create(dict(stages=[stage()], allow_failover=False, isolate_worktree=False))
        manager.wait(run["run_id"])
        report = dc.report(self.root)[0]
        self.assertEqual(report["shadow"]["reason"], "explicit_selection_unavailable")
        self.assertEqual(report["actual"]["model"], "gpt-6-astra")
        self.assertEqual(len(store.ledger.export()["calls"]), 1)

        manager.verdict(run["run_id"], "s1", dict(action="reject", notes="fixture"))
        self.assertEqual(dc.report(self.root)[0]["state"], "review_rejected")

    def test_overlapping_calls_and_partial_usage(self):
        call = self.control(cost="1")
        def attempt(_):
            concurrent = dc.Control(self.root, "fixture", "other", self.pool)
            self.assertIn("cost_limit", concurrent.wrap(None)({})["error"])
            self.assertIn("check_native_receipt", call.wrap(None)({})["error"])
            return dict(ok=False, prompt_sent=True, usage=dict(input_tokens=7))
        call.wrap(attempt)({})
        self.assertIn("check_native_receipt", call.wrap(None)({})["error"])
        record = dc.report(self.root)[-1]
        self.assertEqual(record["usage"]["input_tokens"], 7)
        self.assertEqual(record["state"], "dispatched_unconfirmed")

    def test_expired_evidence_is_not_a_recommendation(self):
        evidence = fixture(self.pool)
        evidence["expires"] = AT
        self.assertEqual(dc.compare(evidence, self.pool, {}, False)["reason"], "stale_snapshot")

    def test_settle_then_check_remaining(self):
        runner = Mock(return_value=dict(ok=True, charges={"billed":dict(amount="0.3", unit="USD")}))
        call = self.control(cost="1.2").wrap(runner)
        self.assertTrue(call({})["ok"])
        self.assertTrue(call({})["dispatch_blocked"])
        self.assertEqual(dc.report(self.root)[0]["before"]["spent"], "0.3")
        self.assertEqual(runner.call_count, 1)

    def test_unconfirmed_survives_restart(self):
        with self.assertRaises(TimeoutError):
            self.control().wrap(Mock(side_effect=TimeoutError))({})
        self.assertIn("check_native_receipt", self.control().wrap(None)({})["error"])

    def test_duration_and_validation(self):
        self.assertIn("duration_limit", self.control(elapsed_ms=999).wrap(None)({})["error"])
        for args in [dict(cost="-1"), dict(retries=True), dict(max_attempt_cost="0")]:
            with self.assertRaises(ValueError):
                self.control(**args)

    def test_conflicting_side_effect_signal_prevents_fallback(self):
        from pool_router import classify_failure
        for key in ("side_effects", "side_effect_possible", "cancelled", "result_unknown", "prompt_sent"):
            self.assertEqual(classify_failure({key: True, "error":"quota exceeded"})[0], "timeout_or_unknown")

    def test_bad_evidence_cannot_change_dispatch(self):
        dc.configure(self.root, {"shadow": {}})
        call = dc.Control(self.root, "fixture", "stage", self.pool).wrap(lambda _: dict(ok=True))
        self.assertTrue(call({})["ok"])
        self.assertEqual(dc.report(self.root)[0]["shadow"]["reason"], "incomplete_snapshot")
