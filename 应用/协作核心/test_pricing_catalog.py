from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from benefits.ledger import task_costs
from call_ledger import CallLedger
from company_usage import Reading, import_reading, read_file
from pricing_catalog import Price, PriceCatalog


T = "2026-01-01T00:00:00+00:00"
RATE = Price("host", "fixture", "api", T, "USD", 1000, "fixture-v1", T, "2", "5", "1", "3", "10")
RAW = dict(input_tokens=1000, output_tokens=200, cache_read_tokens=0, cache_write_tokens=0, reasoning_tokens=0)
META = dict(task_id="task", phase="implement", attempt=1, agent="host", model="fixture",
            usage_profile="native", billing_plan="api")


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()
        self.catalog = PriceCatalog([RATE])
        self.ledger = CallLedger(self.project, catalog=self.catalog)
        for method in ("socket.socket.connect", "subprocess.Popen"):
            guard = patch(method, side_effect=AssertionError("offline only"))
            guard.start()
            self.addCleanup(guard.stop)

    def test_pricing_and_provider_subsets(self):
        for updates, expected in [({}, "3"), (dict(cache_read_tokens=200), "2.8"),
                                  (dict(cache_read_tokens=1000), "2"),
                                  (dict(cache_read_tokens=300, cache_write_tokens=200), "2.9"),
                                  (dict(reasoning_tokens=100), "3.5")]:
            with self.subTest(updates=updates):
                self.assertEqual(RATE.estimate(RAW | updates), dict(unit="USD", amount=expected))
        separate = replace(RATE, cache_in_input=False, reasoning_in_output=False)
        self.assertEqual(separate.estimate(dict(RAW, cache_read_tokens=200, reasoning_tokens=100))["amount"], "4.2")

    def test_missing_and_invalid(self):
        for updates in [dict(input_tokens=None), dict(cache_read_tokens=None), dict(reasoning_tokens=201),
                        dict(cache_write_tokens=1001), dict(output_tokens=False)]:
            self.assertIsNone(RATE.estimate(RAW | updates))
        self.assertIsNone(replace(RATE, cache_write_tokens=None).estimate(dict(RAW, cache_write_tokens=10)))
        self.assertIsNone(self.catalog.snapshot("host", "fixture", "api", "2025-12-31T23:00:00Z"))
        for kwargs in [dict(unit=True), dict(input_tokens="NaN"), dict(verified_at="2026-01-01")]:
            with self.assertRaises(ValueError):
                replace(RATE, **kwargs)
        with self.assertRaises(ValueError):
            self.catalog.add(replace(RATE, effective_from="2026-01-01T01:00:00+01:00", input_tokens="1"))

    def test_reopen_after_price_revision_and_duplicate_import(self):
        first = self.ledger.import_native("receipt", dict(META, record_origin="cli"), T, RAW)
        self.catalog.add(replace(RATE, effective_from="2026-02-01T00:00:00Z", input_tokens="3"))
        self.assertEqual(first, self.ledger.import_native("receipt", dict(META, record_origin="app"), T, RAW))
        self.assertEqual(len(self.ledger.export()["calls"]), 1)
        with self.assertRaises(ValueError):
            self.ledger.import_native("receipt", META, T, dict(RAW, input_tokens=8))
        later = self.ledger.import_native("new", META, "2026-03-01T00:00:00Z", RAW)
        replacement = CallLedger(self.project, catalog=PriceCatalog([replace(RATE, input_tokens="99")]))
        self.assertEqual(replacement.get(first["id"])["result"]["accounting"]["price_estimate"]["amount"], "3")
        self.assertEqual(later["result"]["accounting"]["price_estimate"]["amount"], "4")
        self.assertIsNone(later["result"]["accounting"]["billed"])

    def test_failed_retry_and_missing_price_preserve_cost_categories(self):
        first = {"billed": dict(unit="EUR", amount="0.25"), "subscription": dict(unit="credits", amount="1")}
        self.ledger.import_native("try", META, T, RAW, outcome="failed", charges=first)
        second = {"billed": dict(unit="USD", amount="3.12"), "local_resources": dict(unit="cpu_ms", amount="1")}
        self.ledger.import_native("retry", dict(META, attempt=2, billing_plan="unknown"), T, RAW, charges=second)
        self.ledger.import_native("other", dict(META, task_id="task2"), T, RAW)
        costs = task_costs(self.ledger.export()["calls"], "task")
        self.assertEqual(costs["attempts"], 2)
        groups = costs["categories"]
        self.assertEqual(groups["billed"], dict(known={"EUR": "0.25", "USD": "3.12"}, unknown=0))
        self.assertEqual(groups["price_estimate"], dict(known={"USD": "3"}, unknown=1))
        self.assertEqual(groups["subscription"], dict(known={"credits": "1"}, unknown=1))
        self.assertEqual(groups["local_resources"], dict(known={"cpu_ms": "1"}, unknown=1))

    def test_company_parser_normalizes_cache_once(self):
        self.catalog.add(replace(RATE, host="Claude Code", cache_in_input=False, reasoning_tokens=None))
        path = self.project / "synthetic.jsonl"
        usage = dict(input_tokens=500, output_tokens=200, cache_read_input_tokens=300, cache_creation_input_tokens=200)
        path.write_text(json.dumps(dict(type="assistant", timestamp=T, sessionId="s",
                                        message=dict(id="m", model="fixture", usage=usage))), encoding="utf-8")
        (key, reading), = read_file(path, "Claude Code").items()
        for _ in range(2):
            saved = import_reading(self.ledger, key, reading, task_id="task", plan="api", account_alias="demo")
        self.assertEqual(saved["result"]["accounting"]["price_estimate"]["amount"], "2.9")
        self.assertEqual(self.ledger.page()["total"], 1)

    def test_phase_refinement_requires_matching_result(self):
        for first, second in [("unknown", "implement"), ("implement", "unknown")]:
            key = "phase-" + first
            self.ledger.import_native(key, dict(META, phase=first), T, RAW)
            with self.assertRaises(ValueError):
                self.ledger.import_native(key, dict(META, phase="review"), T, dict(RAW, input_tokens=4))
            result = self.ledger.import_native(key, dict(META, phase=second), T, RAW)
            self.assertEqual(result["metadata"]["phase"], "implement")
            with self.assertRaises(ValueError):
                self.ledger.import_native(key, dict(META, phase="review"), T, RAW)
        self.assertEqual(self.ledger.page()["total"], 2)

    def test_same_request_across_ledger_and_company_apis(self):
        meta = dict(META, phase="unknown", usage_profile="inclusive-native-v1", account_alias="demo")
        direct = self.ledger.import_native("msg", meta, T, RAW)
        reading = Reading(datetime.fromisoformat(T), "", "fixture", 1000, 200, 0, 0, cache_write=0)
        mirror = import_reading(self.ledger, ("host", "s", "msg"), reading,
                                task_id="task", plan="api", account_alias="demo")
        self.assertEqual(direct, mirror)
        self.assertEqual(self.ledger.page()["total"], 1)
        for session in ("one", "two"):
            import_reading(self.ledger, ("AntiGravity", session, "0"), reading,
                           task_id="task", plan="api", account_alias="demo")
        self.assertEqual(self.ledger.page()["total"], 3)

    def test_zero_distinct_from_missing(self):
        for identity, counts in [("zero", dict.fromkeys(RAW, 0)), ("missing", {})]:
            self.ledger.import_native(identity, META, T, counts)
        result = task_costs(self.ledger.export()["calls"], "task")["categories"]
        self.assertEqual(result["price_estimate"], dict(known={"USD": "0"}, unknown=1))
        self.assertEqual(result["billed"], dict(known=None, unknown=2))
