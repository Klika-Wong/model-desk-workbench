"""Offline tests for quota failover inside the authorized model pool.

No real model, network, Git or credential is touched. Every project, card and
pool entry is a temporary fixture; runners are plain Python callables that
return synthetic outcomes.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parent
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

import dispatch_policy  # noqa: E402
from model_cards import ModelCardsStore  # noqa: E402
from model_pool import ModelPoolStore  # noqa: E402
from project_connector import Exchange  # noqa: E402
import pool_router  # noqa: E402
import single_run  # noqa: E402


def card(model, host="workbuddy", tier="standard", enabled=True):
    return {
        "id": f"{host}-{model}".replace("/", "-"),
        "host": host,
        "model": model,
        "tier": tier,
        "default_effort": "medium",
        "enabled": enabled,
    }


def write_cards(root: Path, cards: list[dict]) -> None:
    folder = root / ".workbench"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "models.json").write_text(
        json.dumps({"updated_at": "2026-12-02T00:00:00+00:00", "cards": cards},
                   ensure_ascii=False),
        encoding="utf-8",
    )


def pool_entry(entry_id, model, *, host="workbuddy", account="acct-1",
               priority=0, enabled=True, status="unknown"):
    return {
        "id": entry_id,
        "host": host,
        "native_model": model,
        "account_ref": account,
        "enabled": enabled,
        "priority": priority,
        "capabilities": {"effort_options": ["medium"]},
        "quota_status": status,
        "quota_source": "manual",
        "quota_updated_at": "2026-12-02T00:00:00+00:00",
    }


class ScriptedRunner:
    """Deterministic stand-in for a real executor; records every selection."""

    def __init__(self, script):
        self.script = script
        self.calls: list[dict] = []

    def __call__(self, selection):
        self.calls.append(dict(selection))
        outcome = self.script[selection["model"]]
        if callable(outcome):
            return outcome(selection)
        return dict(outcome)


class QuotaFailoverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.store = ModelCardsStore(self.root)
        self.pool = ModelPoolStore(self.root)

    def _route(self, runner, **values):
        options = dict(host="workbuddy", model="m1", effort="medium",
                       account_ref="acct-1")
        options.update(values)
        return pool_router.route_with_failover(self.root, execute=runner, **options)

    # ------------------------------------------------------------------ #
    # Happy path: quota exhausted -> next authorized candidate
    # ------------------------------------------------------------------ #
    def test_quota_exhausted_switches_to_next_candidate_and_updates_pool(self):
        write_cards(self.root, [card("m1"), card("m2")])
        self.pool.upsert_entry(pool_entry("e1", "m1", priority=10))
        self.pool.upsert_entry(pool_entry("e2", "m2", priority=5))
        runner = ScriptedRunner({
            "m1": {"ok": False, "output": "",
                   "error": "insufficient_quota: credit balance is too low"},
            "m2": {"ok": True, "output": "second candidate done",
                   "applied_config": {"host": "workbuddy", "model": "m2",
                                      "effort": "medium", "account_ref": "acct-1"}},
        })

        result = self._route(runner, allow_failover=True,
                             logical_call_id="logical-quota-1")

        self.assertTrue(result["ok"])
        self.assertEqual(result["outcome"], "completed")
        self.assertEqual(result["logical_call_id"], "logical-quota-1")
        self.assertEqual([c["model"] for c in runner.calls], ["m1", "m2"])
        self.assertEqual(result["applied_config"]["model"], "m2")
        self.assertEqual(len(result["failover_attempts"]), 2)
        first, second = result["failover_attempts"]
        self.assertEqual((first["attempt"], first["entry_id"], first["host"],
                          first["model"], first["account_ref"]), (1, "e1", "workbuddy", "m1", "acct-1"))
        self.assertEqual(first["outcome"], "quota_exhausted")
        self.assertEqual(first["failure_kind"], "quota_exhausted")
        self.assertIn("额度", first["reason"])
        self.assertEqual(second["attempt"], 2)
        self.assertEqual(second["entry_id"], "e2")
        self.assertEqual(second["outcome"], "completed")
        self.assertIsNone(second["failure_kind"])
        # The exhausted candidate is recorded on the pool entry itself.
        states = {entry["id"]: entry["quota_status"]
                  for entry in self.pool.list_entries()}
        self.assertEqual(states, {"e1": "exhausted", "e2": "unknown"})

    # ------------------------------------------------------------------ #
    # Gate boundary
    # ------------------------------------------------------------------ #
    def test_every_candidate_repasses_gate_and_paid_boundary_is_not_crossed(self):
        write_cards(self.root, [
            card("hy4flash-free", tier="fast"),
            card("paid-model", tier="standard"),
        ])
        self.store.save_workflow_settings({"paid_allowed": False})
        self.pool.upsert_entry(pool_entry("paid", "paid-model", priority=0))
        runner = ScriptedRunner({
            "hy4flash-free": {"ok": False, "error": "hit your usage limit"},
        })

        with patch.object(pool_router, "evaluate_dispatch",
                          wraps=dispatch_policy.evaluate_dispatch) as gate:
            result = self._route(runner, model="hy4flash-free", allow_failover=True)

        self.assertFalse(result["ok"])
        self.assertEqual([c["model"] for c in runner.calls], ["hy4flash-free"])
        self.assertEqual([call.kwargs["model"] for call in gate.call_args_list],
                         ["hy4flash-free", "paid-model"])
        self.assertEqual(len(result["failover_attempts"]), 2)
        blocked = result["failover_attempts"][1]
        self.assertEqual(blocked["entry_id"], "paid")
        self.assertEqual(blocked["outcome"], "blocked")
        self.assertEqual(blocked["failure_kind"], "dispatch_gate")
        self.assertIn("free/local", blocked["reason"])
        self.assertIn("没有其他通过门禁", result["reason"])
        # Nothing was executed against the paid model and it was not marked.
        self.assertEqual(self.pool.list_entries()[0]["quota_status"], "unknown")

    def test_initial_request_cannot_bypass_the_gate_even_with_failover(self):
        write_cards(self.root, [card("m1", enabled=False), card("m2")])
        self.pool.upsert_entry(pool_entry("e2", "m2"))
        runner = ScriptedRunner({"m2": {"ok": True, "output": "must not run"}})

        result = self._route(runner, allow_failover=True)

        self.assertFalse(result["ok"])
        self.assertEqual(runner.calls, [])
        self.assertEqual(result["outcome"], "blocked")
        self.assertEqual(result["failover_attempts"][0]["failure_kind"], "dispatch_gate")
        self.assertIn("模型卡已禁用", result["reason"])

    # ------------------------------------------------------------------ #
    # Explicit model constraint
    # ------------------------------------------------------------------ #
    def test_quota_exhaustion_without_authorization_stops_without_switching(self):
        write_cards(self.root, [card("m1"), card("m2")])
        self.pool.upsert_entry(pool_entry("e2", "m2"))
        runner = ScriptedRunner({
            "m1": {"ok": False, "error": "quota exceeded"},
        })

        result = self._route(runner, allow_failover=False)

        self.assertFalse(result["ok"])
        self.assertEqual(result["outcome"], "quota_exhausted")
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(result["applied_config"]["model"], "m1")
        self.assertIn("未授权自动转移", result["reason"])
        self.assertEqual(len(result["failover_attempts"]), 1)

    # ------------------------------------------------------------------ #
    # Unknown outcome / classification
    # ------------------------------------------------------------------ #
    def test_unknown_outcome_is_never_replayed(self):
        write_cards(self.root, [card("m1"), card("m2")])
        self.pool.upsert_entry(pool_entry("e1", "m1", priority=10))
        self.pool.upsert_entry(pool_entry("e2", "m2", priority=5))
        runner = ScriptedRunner({
            "m1": {"ok": False, "output": "partial tool writes",
                   "error": "SSE 未返回 id=5 响应", "prompt_sent": True,
                   "result_unknown": True},
        })

        result = self._route(runner, allow_failover=True)

        self.assertFalse(result["ok"])
        self.assertEqual(result["failure_kind"], "timeout_or_unknown")
        self.assertTrue(result["needs_manual_recovery"])
        self.assertEqual([c["model"] for c in runner.calls], ["m1"])
        self.assertEqual(len(result["failover_attempts"]), 1)

    def test_bare_429_is_rate_limit_and_explicit_quota_wins_over_status(self):
        kind, _ = pool_router.classify_failure(
            {"error": "HTTP 429 Too Many Requests", "http_status": 429})
        self.assertEqual(kind, "rate_limited")
        kind, _ = pool_router.classify_failure(
            {"error": "quota exceeded (HTTP 429)", "http_status": 429})
        self.assertEqual(kind, "quota_exhausted")
        kind, _ = pool_router.classify_failure(
            {"error": "WorkBuddy 未登录：请打开 WorkBuddy 桌面端登录后重试"})
        self.assertEqual(kind, "auth_failed")

    def test_auth_failure_stops_instead_of_trying_another_account(self):
        write_cards(self.root, [card("m1"), card("m2")])
        self.pool.upsert_entry(pool_entry("e2", "m2"))
        runner = ScriptedRunner({
            "m1": {"ok": False, "error": "authentication required"},
        })

        result = self._route(runner, allow_failover=True)

        self.assertEqual(result["failure_kind"], "auth_failed")
        self.assertEqual([c["model"] for c in runner.calls], ["m1"])
        self.assertFalse(result["needs_manual_recovery"])

    # ------------------------------------------------------------------ #
    # Bounded retries / no candidates
    # ------------------------------------------------------------------ #
    def test_attempt_cap_terminates_when_all_candidates_are_exhausted(self):
        write_cards(self.root, [card("m0"), card("m1"), card("m2"), card("m3")])
        for index, model in enumerate(("m1", "m2", "m3", "m4"), 1):
            self.pool.upsert_entry(pool_entry(f"e{index}", model, priority=10 - index))
        runner = ScriptedRunner({
            model: {"ok": False, "error": "insufficient_quota"}
            for model in ("m0", "m1", "m2", "m3")
        })

        result = self._route(runner, model="m0", allow_failover=True, max_attempts=3)

        self.assertFalse(result["ok"])
        self.assertEqual(len(runner.calls), 3)
        self.assertEqual(len(result["failover_attempts"]), 3)
        self.assertEqual([a["attempt"] for a in result["failover_attempts"]], [1, 2, 3])
        self.assertIn("最大尝试次数", result["reason"])
        self.assertNotIn("m3", [c["model"] for c in runner.calls])

    def test_no_enabled_candidate_stops_without_looping(self):
        write_cards(self.root, [card("m1")])
        runner = ScriptedRunner({"m1": {"ok": False, "error": "quota exceeded"}})

        result = self._route(runner, allow_failover=True)

        self.assertFalse(result["ok"])
        self.assertEqual(result["outcome"], "no_candidate")
        self.assertEqual(len(runner.calls), 1)
        self.assertIn("没有其他已启用", result["reason"])

    def test_disabled_pool_entry_is_never_used_as_a_fallback(self):
        write_cards(self.root, [card("m1"), card("m2")])
        self.pool.upsert_entry(pool_entry("off", "m2", enabled=False))
        runner = ScriptedRunner({"m1": {"ok": False, "error": "quota exceeded"}})

        result = self._route(runner, allow_failover=True)

        self.assertEqual([c["model"] for c in runner.calls], ["m1"])
        self.assertEqual(result["outcome"], "no_candidate")

    # ------------------------------------------------------------------ #
    # Fixed result contract
    # ------------------------------------------------------------------ #
    def test_result_contract_fields_are_complete(self):
        write_cards(self.root, [card("m1")])
        runner = ScriptedRunner({"m1": {"ok": False, "error": "quota exceeded"}})

        result = self._route(runner, allow_failover=False,
                             logical_call_id="logical-contract-1")

        self.assertEqual(set(result["requested_config"]),
                         {"host", "model", "effort", "account_ref", "allow_failover"})
        self.assertEqual(set(result["applied_config"]),
                         {"host", "model", "effort", "account_ref"})
        self.assertEqual(result["logical_call_id"], "logical-contract-1")
        self.assertEqual(len(result["failover_attempts"]), 1)
        attempt = result["failover_attempts"][0]
        self.assertEqual(set(attempt),
                         {"attempt", "entry_id", "host", "model", "account_ref",
                          "outcome", "failure_kind", "reason"})
        self.assertEqual(attempt["attempt"], 1)
        dumped = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("api_key", dumped)
        self.assertNotIn("password", dumped)


class SingleRunFailoverIntegrationTests(unittest.TestCase):
    """The opt-in single-run path reuses the same router and stays auditable."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        write_cards(self.root, [card("m1"), card("m2")])
        self.pool = ModelPoolStore(self.root)
        self.pool.upsert_entry(pool_entry("e1", "m1", priority=10))
        self.pool.upsert_entry(pool_entry("e2", "m2", priority=5))

    def test_single_run_switches_candidate_and_keeps_one_logical_call(self):
        calls = []

        def runner(project_root, stage, handoff, **kwargs):
            calls.append(stage["model"])
            if stage["model"] == "m1":
                return {"ok": False, "output": "",
                        "error": "hit your usage limit",
                        "usage": {"input_tokens": None, "output_tokens": None}}
            return {"ok": True, "output": "failover done",
                    "applied_config": {"host": "workbuddy", "model": "m2",
                                       "effort": "medium", "account_ref": "acct-1"},
                    "usage": {"input_tokens": None, "output_tokens": None}}

        result = single_run.run_single(
            self.root, host="workbuddy", model="m1", prompt="带额度转移的单次任务",
            runner=runner, allow_failover=True, account_ref="acct-1",
            logical_call_id="logical-single-1")

        self.assertTrue(result["ok"])
        self.assertEqual(calls, ["m1", "m2"])
        self.assertEqual(result["logical_call_id"], "logical-single-1")
        self.assertEqual(result["applied_config"]["model"], "m2")
        self.assertEqual(len(result["failover_attempts"]), 2)
        self.assertEqual(result["failover_attempts"][0]["failure_kind"], "quota_exhausted")
        self.assertEqual(result["task_state"], "review")
        self.assertEqual(Exchange(self.root).get(result["task_id"])["state"], "review")
        self.assertEqual(result["ledger_result"]["outcome"], "completed")

    def test_single_run_unknown_outcome_is_cancelled_not_requeued(self):
        def runner(project_root, stage, handoff, **kwargs):
            return {"ok": False, "output": "partial",
                    "error": "prompt sent then stream closed",
                    "prompt_sent": True, "result_unknown": True,
                    "usage": {"input_tokens": None, "output_tokens": None}}

        result = single_run.run_single(
            self.root, host="workbuddy", model="m1", prompt="未知结果",
            runner=runner, allow_failover=True, account_ref="acct-1")

        self.assertFalse(result["ok"])
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(result["task_state"], "cancelled")
        self.assertIn("未知", result["reason"])
        self.assertEqual(len(result["failover_attempts"]), 1)
        self.assertEqual(Exchange(self.root).get(result["task_id"])["state"], "cancelled")
        self.assertEqual(result["ledger_result"]["outcome"], "failed")


if __name__ == "__main__":
    unittest.main()
