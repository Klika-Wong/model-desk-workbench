"""Receipt-only policy tests using disposable projects."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import dispatch_control as dc
import policy_review as review
from benefits.estimate import estimate
from benefits.forecast import cache_split, forecast
from test_dispatch_control import fixture
from test_quota_failover import card, write_cards
from test_v6_backend import HOSTS, V6Store, RunManager, stage


def example(store, run):
    shadow = fixture(store.models)
    prices = shadow["prices"]
    for price in prices:
        price.update(cache_read_tokens="0.01", cache_in_input=True)
    shadow["task"].update(cache_read_tokens=0)
    continuity = dict(task="a"*64, evidence="b"*64, rubric="c"*64, blockers="d"*64, approvals="e"*64)
    empty = dict(cost="0", ms=0)
    terms = dict(generation_ms=20, handoff=empty, tools=empty, review=empty,
                 cache_writes=0, reasoning=0, continuity=continuity)
    target = dict(terms, host="workbuddy", model="budget", effort="medium")
    quote = dict(run_id=run["run_id"], updated_at=run["updated_at"], stage_id="s1",
                 current=terms, alternative=target, prefix=200, reusable=0, new_input=0, output=20,
                 min_saving="0.01", max_extra_ms=20, context_allowed=True,
                 switch_authorized=True, quality_ok=True)
    return dict(pricing=dict(prices=prices), shadow=shadow, continuation=quote)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        home = patch.object(Path, "home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)
        write_cards(self.root, [card(x) for x in ("budget", "slow", "expensive")] + [card("gpt-6-astra","codex")])
        self.store = V6Store(self.root, hosts_override=HOSTS)
        self.run = self.store.create_run(dict(auto_start=False, isolate_worktree=False,
            stages=[stage(host="workbuddy", model="expensive", effort="medium")]))
        self.policy = example(self.store, self.run)
        dc.configure(self.root, self.policy)

    def test_preflight_no_dispatch(self):
        def check():
            return estimate(self.store, self.run["run_id"])["insight"]["quote"]
        q = check()
        self.assertEqual(q["action"], "suggest_switch", q)
        self.assertEqual(q["switch"]["cached"], 0)
        self.policy["continuation"]["reusable"] = 200
        dc.configure(self.root, self.policy)
        self.assertEqual(check()["reason"], "insufficient_savings")
        self.assertEqual(self.store.ledger.export()["calls"], [])

    def test_unsafe_or_stale_stays(self):
        for attr, value in [("switch_authorized", False), ("context_allowed", False), ("quality_ok",False),
                            ("updated_at", "old"), ("new_input", 2)]:
            config = dict(self.policy, continuation=dict(self.policy["continuation"], **{attr:value}))
            self.assertEqual(forecast(self.store, self.run, config)["action"], "continue")
        q = self.policy["continuation"]
        q["alternative"]["continuity"] = dict(q["current"]["continuity"], blockers="0"*64)
        self.assertEqual(forecast(self.store,self.run,self.policy)["reason"], "handoff_mismatch")

    def test_measured_cache(self):
        ledger = self.store.ledger
        rid = self.run["run_id"]
        for key, hits in (("initial",0), ("followup",75)):
            ledger.begin(key, dict(session_load=key, agent="codex", model="m", task_id=rid+":s1",
                                  attempt=1, phase="implement", usage_profile="v6-native-stream"))
            ledger.finish(key,"completed",5,[
                dict(id=key+k, metric=k, value=v, quality="actual", source="codex-native")
                for k,v in dict(input_tokens=100,output_tokens=10,cache_read_tokens=hits).items()])
        values=cache_split(self.store,rid)
        self.assertEqual(values["initial"]["hit_rate"],0)
        self.assertEqual(values["followup"]["uncached"],25)

    def test_independent_revert_without_relaxing_limits(self):
        review.change(self.root,"calibration","disable")
        review.change(self.root,"continuation","disable")
        self.assertNotIn("continuation", review.effective(self.root,self.policy))
        review.change(self.root,"continuation","rollback")
        self.assertIn("continuation", review.effective(self.root,self.policy))
        self.assertIsNone(review.active(self.root)["calibration"])
        with self.assertRaises(ValueError):
            review.change(self.root,"continuation","rollback")

    def test_matched_run_gate_and_disable(self):
        rates = iter(["3"]*3+["2"]*3)
        def runner(selection,*a,**kw):
            return dict(ok=True,output="ok",usage=dict(input_tokens=100,output_tokens=40,cache_read_tokens=80),
                        charges=dict(billed=dict(amount=next(rates),unit="USD")))
        manager = RunManager(self.store, runner_override=runner)
        self.addCleanup(manager.shutdown)
        def arm():
            items = []
            for i in range(3):
                row = manager.create(dict(stages=[stage()],isolate_worktree=False))
                rid = row["run_id"]
                finished = manager.wait(rid)
                self.assertEqual(finished["state"], "submitted", finished["stages"][0].get("error"))
                manager.verdict(rid,"s1",dict(action="accept"))
                items.append(dict(run_id=rid, tools=["test"], kind="fix", version="1", currency="USD",
                                  simple=False, expensive=False, controls=[str(i)*64,"a"*64,"b"*64,"c"*64]))
            return items
        spec = dict(policy="continuation",before=arm(),after=arm(),
                    targets=dict(max_mean_ms=60000,min_quality=.9,min_first_pass=.9,min_hit_rate=.75))
        report=review.evaluate(self.store,spec)
        self.assertTrue(report["eligible"],report["checks"])
        review.change(self.root,"continuation","enable",spec)
        rid = spec["after"][0]["run_id"]
        result = estimate(self.store,rid)["insight"]["evaluations"][0]
        self.assertEqual(result["after"]["per_accepted"], "2")
        spec["before"][0]["overheads"] = {"foreign": "split"}
        with self.assertRaises(ValueError):
            review.evaluate(self.store, spec)
        spec["before"][0].pop("overheads")
        with self.assertRaises(ValueError):
            review.change(self.root,"continuation","enable",dict(spec,before=spec["after"],after=spec["before"]))
        self.assertTrue(review.active(self.root)["continuation"]["report"]["eligible"])
        with self.assertRaises(ValueError):
            review.evaluate(self.store,dict(spec,before=spec["after"]))
