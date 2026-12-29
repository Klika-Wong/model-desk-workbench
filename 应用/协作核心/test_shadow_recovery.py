from dataclasses import replace
from unittest import TestCase, main
from unittest.mock import patch

from benefits.recovery import Limits, Native, Proposal, inspect_call, recover, recovery_metrics
from test_shadow_calibration import record, sample


class Recovery(TestCase):
    def setUp(self):
        self.limits = Limits("USD", 10, 2, 10000)
        self.proposal = Proposal(dict(eligible=True, host="codex", model="small", effort="low"),
                                 "USD", 2, 2000, True, True, True, False)
        self.task = sample("run", prices=(2,), status="failed")
        self.task = replace(self.task, calls=(replace(self.task.calls[0], cause="connection"),))
        self.row = record("run-0", "failed")
        self.native = Native("run-0", "failed", "connection")
        for method in ("socket.socket.connect", "subprocess.Popen", "time.sleep"):
            self.enterContext(patch(method, side_effect=AssertionError("offline")))

    def decide(self, **updates):
        args = dict(task=self.task, row=self.row, native=self.native, limits=self.limits,
                    elapsed_ms=1000, proposal=self.proposal)
        return recover(**(args | updates))

    def test_zero_requests_and_missing_reservation(self):
        self.row["result"]["observations"] = [
            dict(metric="requests", value=0, quality="actual", source="v6-executor")]
        self.assertEqual(inspect_call(self.row)[0], "not_dispatched")
        self.assertEqual(inspect_call(self.row, self.native)[0], "dispatched_unconfirmed")
        result = self.decide(task=replace(self.task, calls=()), native=Native("run-0", "not_sent", "connection"))
        self.assertEqual(result["action"], "backoff_same_selection")
        self.assertEqual(result["summary"]["spent"], 0)
        self.row["result"] = None
        self.assertEqual(self.decide(native=None)["state"], "dispatched_unconfirmed")

    def test_not_sent_does_not_reset_attempt_history(self):
        self.row["result"].update(accounting={}, observations=[
            dict(metric="requests", source="v6-executor", quality="actual", value=0)])
        empty = replace(self.task, calls=())
        native = Native("run-0", "not_sent", "connection")
        for ordinal in (3, 4):
            self.row["metadata"]["attempt"] = ordinal
            result = self.decide(task=empty, native=native)
            self.assertFalse(result["would_retry"])
            self.assertEqual(result["next_check"], "retry_cap")
            self.assertEqual(result["summary"]["retries"], ordinal-1)
            self.assertFalse(result["summary"]["coverage"])
        self.row["metadata"]["attempt"] = 2
        self.assertEqual(self.decide(task=empty, native=native)["next_check"], "verify_history")
        for value in (None, 0, True, "4"):
            self.row["metadata"]["attempt"] = value
            self.assertFalse(self.decide(task=empty, native=native)["would_retry"])

    def test_retry_ordinal_is_a_floor_not_an_additional_charge(self):
        task = sample("run", prices=(1, 1), status="failed")
        result = self.decide(task=task, row=record("run-1", "failed", attempt=2),
                             native=replace(self.native, call_id="run-1"))
        self.assertTrue(result["would_retry"])
        self.assertEqual(result["summary"]["retries"], 1)
        self.assertEqual(result["summary"]["spent"], 2)

    def test_transient_outage_then_late_completion(self):
        retry = self.decide()
        self.assertEqual((retry["action"], retry["wait_ms"]), ("backoff_same_selection", 1000))
        self.assertEqual(retry["mode"], "shadow")
        self.assertEqual(self.decide(native=Native("run-0", "completed"))["action"], "review")
        self.assertEqual(self.decide(native=Native("other", "failed", "connection"))["action"], "reconcile")

    def test_persistent_outage_retries_count_against_one_task(self):
        for i in (1, 2):
            key = "run-" + str(i)
            more = sample("run", prices=[1]*(i+1), status="failed")
            more = replace(more, calls=tuple(replace(c, phase="retry" if n else "initial", cause="connection")
                                             for n, c in enumerate(more.calls)))
            decision = self.decide(task=more, row=record(key, "failed"), native=Native(key, "failed", "connection"))
            if i == 1:
                self.assertEqual(decision["wait_ms"], 2000)
            else:
                self.assertEqual(decision["next_check"], "retry_cap")
                self.assertEqual(decision["summary"]["spent"], 3)
                self.assertFalse(decision["would_retry"])
            self.assertEqual(self.decide(task=more)["next_check"], "latest_attempt")

    def test_timeout_needs_native_resolution_and_retains_partial_usage(self):
        self.row["result"].update(
            failover_attempts=[dict(host="codex", model="small", failure_kind="timeout_or_unknown")],
            observations=[dict(metric="input_tokens", value=124, quality="actual"),
                          dict(metric="output_tokens", value=None, quality="unknown")])
        result = self.decide(native=None)
        self.assertEqual(result["state"], "dispatched_unconfirmed")
        self.assertFalse(result["would_retry"])
        self.assertEqual(result["summary"]["last_usage"]["input_tokens"], 124)
        self.assertIsNone(result["summary"]["last_usage"]["output_tokens"])
        self.assertEqual(result["summary"]["spent"], 2)
        self.assertTrue(self.decide(native=Native("run-0", "failed", "timeout"))["would_retry"])
        self.assertFalse(self.decide(native=Native("run-0", "unknown", "connection"))["would_retry"])

    def test_root_causes(self):
        for cause, check in [("revoked", "reauthorize"), ("tool", "check_tool_and_partial_results"),
                             ("quota", "verify_quota_or_request_authorized_fallback"),
                             ("unknown", "diagnose_cause"), ("cancelled", "no_dispatch")]:
            decision = self.decide(native=Native("run-0", "failed", cause))
            self.assertEqual(decision["next_check"], check)
            self.assertFalse(decision["would_retry"])
        self.row["result"]["failover_attempts"] = [dict(host="codex", model="small", failure_kind="auth_failed")]
        self.assertEqual(self.decide(native=None)["next_check"], "reauthorize")
        self.assertFalse(self.decide()["would_retry"])

    def test_review_rejection_alone_never_escalates(self):
        completed = record("run-0")
        self.assertEqual(self.decide(row=completed, native=None)["state"], "completed_pending_review")
        rejected = self.decide(row=completed, native=None, task=replace(self.task, status="rejected"))
        self.assertEqual(rejected["state"], "review_rejected")
        completed["review"] = dict(verdict="rejected")
        result = self.decide(row=completed, native=None)
        self.assertEqual(result["state"], "review_rejected")
        self.assertFalse(result["would_retry"])
        for change in (dict(effort="high"), dict(model="large")):
            proposal = replace(self.proposal, candidate=self.proposal.candidate | change,
                               stronger=True, capability_confirmed=True)
            args = dict(row=completed, native=Native("run-0", "completed", "capability"))
            self.assertEqual(self.decide(**args, proposal=proposal)["action"], "propose_escalation")
            self.assertFalse(self.decide(proposal=proposal)["would_retry"])  # connection cannot escalate
            for option in (dict(pinned=True), dict(capability_confirmed=False), dict(stronger=False)):
                self.assertFalse(self.decide(**args, proposal=replace(proposal, **option))["would_retry"])

    def test_permissions_pending_side_effects_and_pins(self):
        for option in (dict(gate_allowed=False), dict(confirmation_ok=False), dict(side_effect_free=False),
                       dict(side_effect_free=None), dict(candidate={"eligible": False}), dict(pinned=None),
                       dict(currency="EUR"), dict(max_ms=None), dict(max_cost=None)):
            self.assertFalse(self.decide(proposal=replace(self.proposal, **option))["would_retry"])
        self.assertFalse(self.decide(task=replace(self.task, status="accepted"))["would_retry"])
        self.assertFalse(self.decide(row=record("run-0", "failed", task_id="other"))["would_retry"])

    def test_hard_caps_and_preflight(self):
        for changes, expected in [(dict(cost=2), "cost_cap"), (dict(elapsed_ms=1000), "time_cap"),
                                  (dict(retries=0), "retry_cap"), (dict(cost="3.99"), "projected_cost_cap"),
                                  (dict(elapsed_ms=3999), "projected_time_cap"), (dict(currency="EUR"), "verify_spend")]:
            decision = self.decide(limits=replace(self.limits, **changes))
            self.assertEqual(decision["next_check"], expected)
            self.assertFalse(decision["would_retry"])
            self.assertEqual(decision["summary"]["completed_calls"], 0)
        self.assertTrue(self.decide(limits=Limits("USD", 4, 1, 4000))["would_retry"])
        self.assertFalse(self.decide(elapsed_ms=10000)["would_retry"])
        with self.assertRaises(ValueError):
            Limits("USD", "NaN", 2, 10000)
        task = sample("run", prices=(1, None), status="failed")
        res = self.decide(task=task, row=record("run-1", "failed"), native=replace(self.native, call_id="run-1"))
        self.assertEqual((res["summary"]["spent"], res["summary"]["unknown_costs"]), (1, 1))
        self.assertEqual(res["next_check"], "verify_spend")

    def test_recovery_scorecard(self):
        ok, fail = sample("ok", prices=(1, 2, 3)), sample("fail", prices=(3,), status="failed")
        data = recovery_metrics([ok, fail], [("ok-0", "ok-1"), ("ok-0", "ok-1"), ("ok-0", "ok-2")])
        self.assertEqual(data["duplicate_dispatches"], 1)
        self.assertEqual((data["success_rate"], data["mean_ms"], data["cost_per_success"]), (0.5, 2000, 9))
        self.assertIsNone(recovery_metrics([fail], [])["cost_per_success"])
        with self.assertRaises(ValueError):
            recovery_metrics([ok, fail], [("ok-0", "fail-0")])


if __name__ == "__main__":
    main()
