"""Disposable live entry tests. No provider or real task data."""
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import dispatch_control as dc
from benefits.costs import view
from call_ledger import CallLedger
from local_plan import LocalPlan
from model_pool import ModelPoolStore
from project_connector import Exchange
from single_run import run_single
from test_dispatch_control import fixture
from test_local_steps import BASE, HYBRID, SEARCH
from test_quota_failover import write_cards, card


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        home = patch.object(Path, "home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)
        self.pool = ModelPoolStore(self.root)
        self.snapshot = fixture(self.pool)
        write_cards(self.root, [card(k) for k in ("expensive", "slow", "budget")])
        self.ex = Exchange(self.root)
        (self.root / "sample.py").write_text("bad")
        self.task = self.ex.enqueue("repair", "check", ["sample.py"], ["verified"])["id"]

    def invoke(self, runner, **kw):
        return run_single(self.root, task_id=self.task, host="workbuddy", model="expensive",
                          account_ref="fixture-alias", prompt="repair", runner=runner, **kw)

    def costs(self):
        with self.ex.connect() as db:
            return view(db, self.task, True)

    def test_pin_versions_and_units(self):
        dc.configure(self.root, {"pricing": {"prices": self.snapshot["prices"]}})
        reply = dict(ok=True, output="ok", usage=dict(input_tokens=100, output_tokens=50),
                     charges=dict(billed=dict(amount="1.55", unit="USD"),
                                  subscription=dict(amount="5", unit="credits")))
        x = self.invoke(lambda *args, **kw: reply)
        self.assertTrue(x["ok"], x.get("reason"))
        dc.configure(self.root, {})
        costs = self.costs()["categories"]
        self.assertEqual(costs["billed"]["known"], {"USD":"1.55"})
        self.assertEqual(costs["subscription"]["known"], {"credits":"5"})
        self.assertEqual(costs["price_estimate"]["known"], {"USD":"0.45"})
        self.assertEqual(costs["local_resources"]["unknown"], 1)
        self.assertIn("price_version", CallLedger(self.root).get(x["call_id"])["metadata"])

    def test_attempts_have_distinct_prices(self):
        dc.configure(self.root, {"pricing": {"prices": self.snapshot["prices"]}})
        def run(root, stage, handoff, **kw):
            first = stage["model"] == "expensive"
            return dict(ok=not first, output="done" if not first else "",
                        error="insufficient_quota" if first else "", usage=dict(input_tokens=100, output_tokens=0),
                        charges={"billed":dict(amount="1", unit="USD" if first else "EUR")})
        result = self.invoke(run, allow_failover=True)
        self.assertTrue(result["ok"], result.get("reason"))
        totals = self.costs()
        self.assertEqual(totals["attempts"], 2)
        self.assertEqual(totals["categories"]["billed"]["known"], {"EUR":"1", "USD":"1"})
        self.assertEqual(totals["categories"]["price_estimate"]["known"], {"USD":"0.4"})

    def plan(self, search, **options):
        edit = replace(SEARCH, step_id="repair", kind="edit", depends_on=("find",))
        return LocalPlan((SEARCH, edit), BASE, HYBRID, {(self.root, self.task, SEARCH): search}, **options)

    def test_real_claim_and_local_prefix(self):
        search = Mock(return_value=dict(ok=True, evidence="private-marker"))
        def runner(root, stage, handoff, **kw):
            self.assertNotIn("private-marker", stage["prompt"])
            self.assertIn("file_search", stage["prompt"])
            (root/"sample.py").write_text("fixed")
            return dict(ok=True, output="ready")
        x = self.invoke(runner, local_plan=self.plan(search))
        self.assertTrue(x["ok"], x.get("reason"))
        self.assertEqual((self.root/"sample.py").read_text(), "fixed")
        self.assertEqual(x["plan_receipt"]["steps"][0]["model_calls"], 0)
        self.assertEqual(x["task_state"], "review")
        self.assertEqual(search.call_count, 1)

    def test_no_replay_when_uncertain(self):
        runner = Mock()
        search = Mock(side_effect=TimeoutError)
        x = self.invoke(runner, local_plan=self.plan(search))
        self.assertEqual(x["task_state"], "cancelled")
        self.assertEqual((search.call_count, runner.call_count), (1, 0))

    def test_simple_bypasses_planning(self):
        search = Mock()
        result = self.invoke(Mock(return_value=dict(ok=True, output="ok")), local_plan=self.plan(search, simple=True))
        self.assertEqual(result["plan_receipt"]["plan"], "single")
        search.assert_not_called()

    def test_calibration_reads_reviewed_v6_runs(self):
        from test_v6_backend import stage, HOSTS, V6Store, RunManager
        store = V6Store(self.root, hosts_override=HOSTS)
        manager = RunManager(store, runner_override=lambda *a, **k: dict(ok=True, output="done",
                             charges={"billed": dict(amount="0.1", unit="USD")}))
        self.addCleanup(manager.shutdown)
        selection = stage(host="workbuddy", model="budget", effort="medium")
        rid = manager.create(dict(stages=[selection], isolate_worktree=False))["run_id"]
        manager.wait(rid)
        refs = [dict(run_id=rid, kind="routine_edit", tools=["diff"], version="1", currency="USD")]
        from benefits.runtime import history
        self.assertEqual(history(store, refs)[0].status, "pending")
        manager.verdict(rid, "s1", dict(action="accept"))
        self.assertEqual(history(store, refs)[0].status, "accepted")
        split = datetime.now(timezone.utc)
        report = dc.compare(self.snapshot, self.pool, {}, False, project=self.root,
                            calibration=dict(runs=refs, holdout=split.isoformat(), min_final_rate=0.5))
        rank = report["calibration"]
        self.assertEqual(rank["mode"], "capability_rules")
        self.assertEqual(sum(r["accepted"] for r in rank["reports"]), 1)
        self.assertEqual(report["recommended"]["model"], "budget")
        refs[0]["version"] = "old"
        report = dc.compare(self.snapshot, self.pool, {}, False, project=self.root,
                            calibration=dict(runs=refs, holdout=split.isoformat(), min_final_rate=0.5))
        self.assertEqual(sum(r["accepted"] for r in report["calibration"]["reports"]), 0)
