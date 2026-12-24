"""D03 fixtures: actual smoke report code with fictional adapters, policy and ledger."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

adapter = ModuleType("stage_executors")
adapter.WorkbuddyGatewayAcp = Mock(side_effect=AssertionError("no live adapter"))
adapter.discover_gateway = Mock(side_effect=AssertionError("no live gateway"))
adapter.run_workbuddy_job_stage = Mock(side_effect=AssertionError("no live dispatch"))
policy = ModuleType("dispatch_policy")
policy.evaluate_dispatch = Mock(side_effect=AssertionError("no real dispatch policy"))
ledger = ModuleType("call_ledger")
ledger.CallLedger = Mock(side_effect=AssertionError("no real ledger"))
with patch.dict(sys.modules, {"stage_executors": adapter, "dispatch_policy": policy, "call_ledger": ledger}):
    import check_workbuddy_gateway as smoke
    import run_gateway_acceptance as worker


def obs(metric, value, quality="actual"):
    return dict(metric=metric, value=value, quality=quality, source="fictional-job")


class OfflineResponseConsistency(unittest.TestCase):
    def run_probe(self, body="GATEWAY_OK", *, model="fixture-v1", usage=(), measured=True,
                  healthy=True, allowed=True, ok=True, unknown=False):
        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as stack:
            root = Path(directory)
            stdout = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stack.enter_context(patch.dict(os.environ, {"CODEBUDDY_GATEWAY_PASSWORD": "fixture-only"}, clear=True))
            stack.enter_context(patch.object(sys, "argv", [
                "check_workbuddy_gateway", "--project", str(root), "--run",
                "--model", "fixture-v1", "--effort", "high",
            ]))
            health = stack.enter_context(patch.object(smoke, "discover_gateway", side_effect=None if healthy else OSError("fixture health failed")))
            gate = stack.enter_context(patch.object(smoke, "evaluate_dispatch", return_value={"allow": allowed}))
            result = dict(ok=ok, prompt_sent=True, result_unknown=unknown, output=body,
                          applied_config={"model": model, "effort": "high"}, diagnostics={"phase": "fixture"})
            execution = stack.enter_context(patch.object(smoke, "run_workbuddy_job_stage", return_value=result))
            calls = stack.enter_context(patch.object(smoke, "CallLedger"))
            if measured:
                calls.return_value.get.return_value = dict(result={"outcome": "completed", "observations": list(usage)})
            else:
                calls.return_value.get.side_effect = ValueError("fixture absent")
            rc = smoke.main()
            row = json.loads(stdout.getvalue())
            self.assertEqual(health.call_count, 1)
            self.assertEqual(gate.call_count, int(healthy))
            self.assertEqual(execution.call_count, int(healthy and allowed))
            return rc, row

    def test_text_mismatch_does_not_erase_route_or_measurements(self):
        rc, row = self.run_probe("The mock reply is GATEWAY_OK.", usage=(obs("input_tokens", 0), obs("output_tokens", None, "unknown")))
        self.assertEqual(rc, 1)
        self.assertTrue(row["gateway_reachable"])
        self.assertTrue(row["ledger_completed"])
        self.assertFalse(row["response_matches"])
        self.assertEqual(row["response_status"], "mismatch")
        self.assertEqual(row["model_status"], "match")
        self.assertEqual(row["reported_model"], "fixture-v1")
        self.assertEqual(row["model_source"], "gateway_job")
        self.assertEqual(row["measured_usage"], {"input_tokens": 0, "output_tokens": None})
        self.assertNotIn("The mock reply", json.dumps(row))

    def test_exact_token_is_strict_and_metrics_do_not_determine_success(self):
        for body, passes in ((" \nGATEWAY_OK\t ", True), ("GATEWAY_OK.", False),
                             (chr(96)+"GATEWAY_OK"+chr(96), False), ("gateway_ok", False),
                             ("GATEWAY_OK\nGATEWAY_OK", False)):
            with self.subTest(body=body):
                rc, row = self.run_probe(body)
                self.assertEqual(row["response_matches"], passes)
                self.assertEqual(row["response_status"], "match" if passes else "mismatch")
                self.assertEqual(rc, 0 if passes else 1)
                self.assertEqual(row["measured_usage"], {"input_tokens": None, "output_tokens": None})

    def test_missing_and_different_model_are_not_the_same_observation(self):
        for model, status in ((None, "unknown"), ("fixture-v2", "mismatch")):
            with self.subTest(model=model):
                rc, row = self.run_probe(model=model)
                self.assertEqual(rc, 1)
                self.assertTrue(row["response_matches"])
                self.assertFalse(row["model_applied"])
                self.assertEqual(row["model_status"], status)
                self.assertEqual(row["reported_model"], model)

    def test_missing_body_preserves_observable_route_and_usage(self):
        rc, row = self.run_probe(None, ok=False, unknown=True,
                                 usage=(obs("input_tokens", 13), obs("output_tokens", True),
                                        obs("output_tokens", 7), obs("output_tokens", 9)))
        self.assertEqual(rc, 1)
        self.assertEqual(row["status"], "smoke_failed_no_retry")
        self.assertTrue(row["result_unknown"])
        self.assertFalse(row["response_matches"])
        self.assertEqual(row["response_status"], "missing")
        self.assertEqual(row["reported_model"], "fixture-v1")
        self.assertEqual(row["measured_usage"], {"input_tokens": 13, "output_tokens": None})

    def test_health_and_dispatch_remain_separate_no_later_gate_or_adapter(self):
        self.assertEqual(self.run_probe(healthy=False)[1]["status"], "gateway_discovery_failed")
        self.assertEqual(self.run_probe(allowed=False)[1]["status"], "dispatch_gate_denied")

    def test_receipt_absent_keeps_other_fields_no_retry(self):
        rc, row = self.run_probe(measured=False)
        self.assertEqual(rc, 1)
        self.assertEqual(row["status"], "smoke_error_no_retry_check_ledger")
        self.assertTrue(row["gateway_reachable"])
        self.assertEqual(row["reported_model"], "fixture-v1")
        self.assertTrue(row["response_matches"])
        self.assertEqual(row["measured_usage"], {"input_tokens": None, "output_tokens": None})
        self.assertIsNone(row["ledger_completed"])

    def test_detached_summary_retains_four_separate_axes(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as stack:
            output, lock = (Path(directory) / item for item in ("report.json", "active.lock"))
            lock.touch()
            stack.enter_context(patch.dict(os.environ, {"CODEBUDDY_GATEWAY_PASSWORD": "fixture"}, clear=True))
            stack.enter_context(patch.object(worker, "wait_for_idle", return_value=True))
            fake = {"status": "smoke_failed_no_retry", "gateway_reachable": True,
                    "response_matches": False, "response_status": "mismatch",
                    "reported_model": "fixture-v1", "model_status": "match", "model_source": "gateway_job",
                    "measured_usage": {"input_tokens": 0, "output_tokens": None},
                    "output": "fictional raw body"}
            run = stack.enter_context(patch.object(worker, "subprocess", wraps=subprocess))
            run.run = Mock(return_value=SimpleNamespace(returncode=1, stdout=json.dumps(fake)))
            self.assertEqual(worker.worker(output, lock, 1), 1)
            self.assertEqual(run.run.call_count, 1)
            receipt = json.loads(output.read_text(encoding="utf8"))
            self.assertEqual(receipt["status"], "failed_no_retry")
            retained = receipt["probe"]
            self.assertEqual(retained, {k:v for k,v in fake.items() if k != "output"})
            self.assertFalse(lock.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
