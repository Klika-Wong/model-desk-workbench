"""Desktop memory contracts. Only synthetic data in temporary projects."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from v6_store import V6Store


class MemoryViewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = V6Store(Path(tmp.name), hosts_override={})

    def seed(self, count):
        stamp = datetime.now(timezone.utc).isoformat()
        with (self.store.memory.events_dir / "sample.jsonl").open("x", encoding="utf8") as f:
            for i in range(count):
                payload = dict(title="条目 " + str(i), text="甲" * 350 + f" END {i}!")
                if i == 0:
                    payload.update(agent_sources=[dict(client="demo")], previous_import="m101")
                for j, action in enumerate(("propose", "confirm")):
                    print(json.dumps(dict(seq=i*2+j+1, ts=stamp, type=action, entry_id=f"m{i}",
                                          actor="user", kind="fact", scope="project",
                                          payload=payload if not j else {})), file=f)

    def view(self, mode, **kwargs):
        return self.store.memory_view(dict(view=mode, **kwargs))

    def test_pages_preserve_order_and_do_not_decode_bodies(self):
        self.seed(102)
        expected = self.store.memory_query("active")["entries"]
        with patch.object(self.store.memory, "_row_to_entry", side_effect=AssertionError):
            pages = [self.view("auto", offset=n) for n in (0, 50, 100)]
            self.assertEqual([len(p["entries"]) for p in pages], [50, 50, 2])
            self.assertEqual([e["id"] for p in pages for e in p["entries"]], [e["id"] for e in expected])
            self.assertEqual(self.view("list", offset=9999)["offset"], 100)
            self.assertEqual(self.view("list", offset=-1)["offset"], 0)
            for p in pages:
                self.assertEqual(p["total"], 102)
                self.assertFalse({"canvas_layout", "context_blocks"} & p.keys())
                self.assertFalse({"text", "body", "payload", "evidence"} & p["entries"][0].keys())

    def test_untruncated_search_detail_and_related(self):
        self.seed(102)
        self.assertEqual(self.view("matches", q=" end 0! ")["ids"], ["m0"])
        self.assertEqual(self.view("list", q="END 0!")["total"], 1)
        self.assertEqual(self.view("list", q="条目 0 条目 0")["total"], 1)
        self.assertEqual(self.view("list", q="END  0!")["total"], 0)
        detail = self.view("detail", id="m0")
        self.assertTrue(detail["entry"]["text"].endswith("END 0!"))
        self.assertEqual([i["id"] for i in detail["related"]], ["m101"])
        with self.assertRaises(ValueError):
            self.view("detail", id="not-in-project")

    def test_canvas_preserves_positions_and_context_is_lazy(self):
        self.seed(3)
        layout = dict(version=1, nodes=[dict(id="m1")], edges=[])
        self.store.set_value("canvas", layout)
        self.store.archive.capture("档案" * 500)
        data = self.view("auto")
        self.assertEqual(data["view"], "canvas")
        self.assertEqual(data["canvas_layout"], layout)
        self.assertNotIn("context_blocks", data)
        self.assertEqual(len(data["entries"][0]["text"]), 240)
        preview = self.view("context")["context_blocks"][0]
        self.assertEqual((len(preview["content"]), preview["chars"]), (160, 1000))
        self.assertEqual(len(self.store.memory_query()["context_blocks"][0]["content"]), 1000)

    def test_compact_mutations_preserve_auth_and_legacy_response(self):
        proposal = dict(action="propose", title="样例", text="全新记录", response="compact")
        with self.assertRaises(PermissionError):
            self.store.memory_mutate(proposal)
        with patch.object(self.store, "memory_query", side_effect=AssertionError):
            self.assertTrue(self.store.memory_mutate(proposal, authenticated=True)["saved"])
        eid = self.view("list")["entries"][0]["id"]
        result = self.store.memory_mutate(dict(action="discard", entry_id=eid), authenticated=True)
        self.assertIn("context_blocks", result)
        self.assertEqual(self.view("list")["total"], 0)
        self.assertEqual(self.view("list", stage="discarded")["total"], 1)
        self.assertEqual(self.view("list", stage="all")["count"], 1)
        with self.assertRaises(ValueError):
            self.view("invalid")
