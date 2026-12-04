"""Model pool persistence and read-only candidate contract, no real models."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parent
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from model_pool import ModelPoolStore, POOL_FIELDS  # noqa: E402

# Synthetic placeholder used only to prove nested credential keys are rejected.
# It is not a real credential.
SYNTHETIC_NOT_A_CREDENTIAL = "SYNTHETIC_NOT_A_CREDENTIAL"


def make_entry(entry_id, *, host="workbuddy", model="real-model", priority=0,
               enabled=True, status="unknown", account="acct-1"):
    return {
        "id": entry_id, "host": host, "native_model": model, "account_ref": account,
        "enabled": enabled, "priority": priority, "capabilities": {"effort_options": ["high"]},
        "quota_status": status, "quota_source": "manual", "quota_updated_at": "2026-12-02T00:00:00+00:00",
    }


class ModelPoolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / "proj"
        self.project.mkdir()
        self.store = ModelPoolStore(self.project)

    def test_file_location_and_exact_contract_fields(self):
        self.store.upsert_entry(make_entry("p1"))
        path = self.project / ".workbench" / "model_pool.json"
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(data["entries"]), 1)
        self.assertEqual(set(data["entries"][0]), set(POOL_FIELDS))
        self.assertEqual(data["entries"][0]["project"], str(self.project.resolve()))

    def test_persistence_across_instances_and_reject_credentials(self):
        self.store.upsert_entry(make_entry("p1", model="hy4flash-free"))
        reloaded = ModelPoolStore(self.project)
        self.assertEqual(reloaded.list_entries()[0]["native_model"], "hy4flash-free")
        with self.assertRaises(ValueError):
            reloaded.upsert_entry(dict(make_entry("p2"), password="secret"))
        with self.assertRaises(ValueError):
            reloaded.upsert_entry(dict(make_entry("p2"), api_token="secret"))
        self.assertEqual(len(reloaded.list_entries()), 1)
        raw = (self.project / ".workbench" / "model_pool.json").read_text(encoding="utf-8")
        self.assertNotIn("secret", raw)
        self.assertNotIn("password", raw)

    def test_ordered_candidates_only_enabled_and_priority_sorted(self):
        self.store.upsert_entry(make_entry("low", host="workbuddy", priority=1))
        self.store.upsert_entry(make_entry("high", host="workbuddy", priority=9))
        self.store.upsert_entry(make_entry("off", host="workbuddy", priority=99, enabled=False))
        self.store.upsert_entry(make_entry("codex", host="codex", priority=50))
        ordered = self.store.list_ordered_candidates(host="workbuddy")
        self.assertEqual([e["id"] for e in ordered], ["high", "low"])
        self.assertEqual([e["id"] for e in self.store.list_ordered_candidates("codex")], ["codex"])
        self.assertEqual(len(self.store.list_ordered_candidates("local")), 0)

    def test_unknown_quota_never_becomes_zero_or_sufficient(self):
        self.store.upsert_entry(make_entry("u1", status="unknown"))
        entry = self.store.list_ordered_candidates()[0]
        self.assertEqual(entry["quota_status"], "unknown")
        self.assertNotIn("remaining_quota", entry)
        self.assertNotIn("quota", entry)

    def test_set_enabled_persists_and_validation(self):
        self.store.upsert_entry(make_entry("e1"))
        self.store.set_enabled("e1", False)
        self.assertFalse(ModelPoolStore(self.project).list_entries()[0]["enabled"])
        self.assertEqual(self.store.list_ordered_candidates(), [])
        with self.assertRaises(ValueError):
            self.store.set_enabled("e1", "false")
        with self.assertRaises(KeyError):
            self.store.set_enabled("missing", True)

    def test_cross_project_isolation_and_wrong_project_rejected(self):
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        self.store.upsert_entry(make_entry("only-here"))
        self.assertEqual(ModelPoolStore(other).list_entries(), [])
        with self.assertRaises(ValueError):
            self.store.upsert_entry(dict(make_entry("bad"), project=str(other)))

    def test_merge_keeps_untouched_fields_and_rejects_bad_values(self):
        self.store.upsert_entry(make_entry("m1", account="acct-a", priority=3))
        self.store.upsert_entry({"id": "m1", "quota_status": "exhausted"})
        merged = self.store.list_entries()[0]
        self.assertEqual(merged["account_ref"], "acct-a")
        self.assertEqual(merged["priority"], 3)
        self.assertEqual(merged["quota_status"], "exhausted")
        for bad in ({"id": "m1", "enabled": "yes"}, {"id": "m1", "priority": "3"},
                    {"id": "m1", "quota_status": "sufficient"}, {"id": " ", "host": "x"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.store.upsert_entry(bad)

    def test_nested_credential_keys_rejected_and_file_unchanged(self):
        """F3: dict/list nesting, case and underscore variants must all fail without writing."""
        self.store.upsert_entry(make_entry("keep"))
        path = self.project / ".workbench" / "model_pool.json"
        original = path.read_text(encoding="utf-8")
        nested_cases = (
            {"token": SYNTHETIC_NOT_A_CREDENTIAL},
            {"password": SYNTHETIC_NOT_A_CREDENTIAL},
            {"cookie": SYNTHETIC_NOT_A_CREDENTIAL},
            {"api_key": SYNTHETIC_NOT_A_CREDENTIAL},
            {"Authorization": SYNTHETIC_NOT_A_CREDENTIAL},
            {"nested": {"deep": [{"SECRET": SYNTHETIC_NOT_A_CREDENTIAL}]}},
            {"nested": [{"Bearer": SYNTHETIC_NOT_A_CREDENTIAL}, {"ok": "value"}]},
        )
        for caps in nested_cases:
            with self.subTest(caps=caps), self.assertRaises(ValueError):
                self.store.upsert_entry(dict(make_entry("bad"), capabilities=caps))
            self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.assertEqual([e["id"] for e in self.store.list_entries()], ["keep"])

    def test_planted_nested_credential_in_file_is_never_returned(self):
        """F3: a tampered file with nested credentials fails on the read path too."""
        self.store.upsert_entry(make_entry("keep"))
        path = self.project / ".workbench" / "model_pool.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["entries"][0]["capabilities"] = {"outer": {"session_token": SYNTHETIC_NOT_A_CREDENTIAL}}
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(ValueError):
            ModelPoolStore(self.project).list_entries()
        with self.assertRaises(ValueError):
            ModelPoolStore(self.project).list_ordered_candidates()


if __name__ == "__main__":
    unittest.main()
