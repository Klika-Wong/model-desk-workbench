import json
from unittest import TestCase
from unittest.mock import Mock, patch

from pool_router import route_with_failover
from pricing_catalog import Price, PriceCatalog
from resource_state import ResourceSample
from shadow_router import recommend, TIERS


AT = "2026-01-01T00:00:00Z"


def snapshot(kind="echo"):
    task = dict(kind=kind, tools=["diff"], permissions=["read"], input_tokens=200,
                output_tokens=20, currency="USD")
    entries, checks, records, catalog = [], {}, [], PriceCatalog()
    for model, rate, delay in [("expensive", "3", 1), ("budget", "1", 40), ("slow", "1", 90)]:
        catalog.add(Price("host", model, "api", AT, "USD", 1000, "fixture", AT, rate, rate))
        options = ["low", "medium", "high"]
        capabilities = dict(ready=True, version="1", tools=["diff"], tasks=list(TIERS), billing_plan="api",
                            effort_options=options)
        entries.append(dict(id=model, host="host", native_model=model, account_ref="fixture-alias",
                            enabled=True, quota_status="available", capabilities=capabilities))
        sample = ResourceSample("fixture-alias", model, 1000, 200, 20, 300, 220, True)
        for effort in options:
            identity = dict(account="fixture-alias", model=model, executor="host", preset=effort, version="1")
            checks[model, effort] = dict(allow=True, permissions=["read"], latency_ms=delay,
                                         identity=identity, sample=sample)
            records.append(dict(identity, kind=kind, status="accepted", independent=True, current=True,
                                risk="high", input_tokens=300, output_tokens=100, reference="fixture"))
    return dict(task=task, entries=entries, checks=checks, observations=records, catalog=catalog, at=AT)


class ShadowTests(TestCase):
    def test_classification_and_cost_before_latency(self):
        for kind, effort in {"smoke": "low", "echo": "low", "log_summary": "low", "routine_edit": "medium",
                             "cross_module_debug": "high", "critical_review": "high"}.items():
            with self.subTest(kind=kind):
                report = recommend(**snapshot(kind))
                self.assertEqual(report["recommended"], dict(host="host", model="budget", effort=effort))

    def test_explicit_choices_never_substituted(self):
        exact = dict(host="host", model="expensive", effort="high")
        self.assertEqual(recommend(**snapshot(), override=exact)["recommended"], exact)
        for field in exact:
            report = recommend(**snapshot(), override={field: "unavailable"})
            self.assertIsNone(report["recommended"])
            self.assertEqual(report["reason"], "explicit_selection_unavailable")

    def test_filter_reasons(self):
        for reason, mutate in [
                ("quota_unknown", lambda e, c: e.update(quota_status="unknown")),
                ("quota_exhausted", lambda e, c: e.update(quota_status="exhausted")),
                ("model_unavailable", lambda e, c: e.update(enabled=False)),
                ("tool_mismatch", lambda e, c: e["capabilities"].update(tools=[])),
                ("permission_denied", lambda e, c: c.update(permissions=[])),
                ("price_unknown", lambda e, c: e["capabilities"].update(billing_plan="absent")),
                ("context_reserve_threshold", lambda e, c: c.update(
                    sample=ResourceSample("fixture-alias", "budget", 220, 200, 20, 300, 220, True))),
                ("request_exceeds_quota", lambda e, c: c.update(
                    sample=ResourceSample("fixture-alias", "budget", 1000, 200, 20, 50, 220, True))),
                ("resource_binding_unverified", lambda e, c: c.update(identity={}))]:
            data = snapshot()
            mutate(data["entries"][1], data["checks"]["budget", "low"])
            report = recommend(**data, override=dict(model="budget", effort="low"))
            with self.subTest(reason=reason):
                self.assertIsNone(report["recommended"])
                self.assertIn(reason, [entry["reason"] for entry in report["candidates"]])

    def test_review_needs_independent_evidence(self):
        data = snapshot("critical_review")
        for record in data["observations"]:
            record.update(independent=False)
        self.assertIsNone(recommend(**data)["recommended"])

    def test_route_audit_omits_private_fields_and_does_not_dispatch(self):
        rows = []
        pool = Mock()
        pool.list_ordered_candidates.return_value = []
        execute = Mock(return_value=dict(ok=True, output="private"))
        args = dict(host="host", model="expensive", effort="medium", account_ref="fixture-alias",
                    logical_call_id="call", gate=Mock(return_value=dict(allow=True)), pool=pool, execute=execute)
        with patch("subprocess.Popen", side_effect=AssertionError), patch("socket.socket.connect", side_effect=AssertionError):
            baseline = route_with_failover(None, **args)
            execute.reset_mock()
            result = route_with_failover(None, **args, shadow=dict(snapshot(), sink=rows.append))
        self.assertEqual(result, baseline)
        execute.assert_called_once()
        self.assertEqual(rows[0]["actual"]["model"], "expensive")
        self.assertEqual(rows[0]["recommended"]["model"], "budget")
        self.assertNotIn("private", json.dumps(rows))
        self.assertNotIn("fixture-alias", json.dumps(rows))
        with self.assertLogs("pool_router", level="WARNING"):
            failed = route_with_failover(None, **args, shadow=dict(snapshot(), sink=Mock(side_effect=OSError)))
        self.assertEqual(failed, baseline)
        self.assertEqual(execute.call_count, 2)
