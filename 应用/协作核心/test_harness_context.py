"""Synthetic multi-reader regression tests for the pinned project context."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from memory_flow import MemoryFlow
from shared_memory import pinned_context, brief_delta


class HarnessContextTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for name in ("_init_version_control", "_version_control_commit"):
            guard = patch.object(MemoryFlow, name)
            guard.start()
            self.addCleanup(guard.stop)
        self.m = MemoryFlow(self.root)

    def pin(self, title, body, evidence=None, scope="project", stage="import"):
        ident = self.m.append_event("user", stage, "fact", dict(title=title,body=body,scope=scope),
                                    evidence=evidence)["entry_id"]
        self.m.append_event("user","pin","fact",{},entry_id=ident)
        return ident

    def test_cross_reader_live_evidence_and_next_eligible_pin(self):
        path = self.root / "proof"
        path.write_bytes(b"ok")
        ids = [self.pin(str(i),str(i)) for i in range(5)]
        latest = self.pin("proof","active",{"files":[dict(path="proof",sha256=hashlib.sha256(b"ok").hexdigest())]})
        self.assertEqual(pinned_context(self.m)[0]["id"],latest)
        other = MemoryFlow(self.root)
        with patch.object(other,"_load_events",side_effect=AssertionError("replay")), \
             patch.object(other,"_row_to_entry",side_effect=AssertionError("full decode")):
            path.write_bytes(b"no")
            self.assertEqual([r["id"] for r in pinned_context(other)],ids[::-1])
            path.unlink()
            self.assertEqual(len(pinned_context(other)),5)
            path.write_bytes(b"ok")
            self.assertEqual(pinned_context(other)[0]["id"],latest)
        self.m.append_event("user","unpin","fact",{},entry_id=latest)
        self.assertEqual([r["id"] for r in pinned_context(other)],ids[::-1])

    def test_repeated_evidence_is_streamed_once_per_warm_assembly(self):
        import memory_flow
        data = bytes(range(256))*1024 + b"end"
        file = self.root / "large"
        file.write_bytes(data)
        evidence = {"files":[dict(path="large",sha256=hashlib.sha256(data).hexdigest())]}
        for title in ("first","second"):
            self.pin(title,"text",evidence)
        self.assertEqual(len(pinned_context(self.m)),2)
        with patch.object(memory_flow,"_sha256_file",wraps=memory_flow._sha256_file) as count:
            self.assertEqual(len(pinned_context(self.m)),2)
            self.assertEqual(count.call_count,1)
            file.write_bytes(data[:-1]+b"!")
            self.assertEqual(pinned_context(self.m),[])
            self.assertEqual(count.call_count,2)

    def test_missing_evidence_on_cold_start_can_recover(self):
        ident = self.pin("proof","present",{"files":[dict(path="proof",sha256=hashlib.sha256(b"ok").hexdigest())]})
        self.assertEqual(pinned_context(self.m),[])
        (self.root / "proof").write_bytes(b"ok")
        self.assertEqual(pinned_context(self.m)[0]["id"],ident)

    def test_upper_bound_full_digest_and_isolation(self):
        self.pin("draft","candidate",stage="propose")
        self.pin("secret","private",scope="private")
        a = self.pin("same","x"*500+"a")
        b = self.pin("same","x"*500+"b")
        c = self.pin("same","x"*500+"a")
        result = pinned_context(self.m,57)
        self.assertEqual([r["id"] for r in result],[c,b])
        self.assertEqual(result[0]["also_ids"],[a])
        self.assertEqual(sum(len(x["body"]) for x in result),57)
        self.assertTrue(all(x["truncated"] for x in result))
        with patch.object(self.m,"indexed_entries",side_effect=AssertionError):
            self.assertEqual(pinned_context(self.m,0),[])
            for bad in (-1,1201,True):
                with self.assertRaises(ValueError):
                    pinned_context(self.m,bad)

    def test_receipts_are_scoped_and_apply_removal(self):
        a = self.pin("one","1")
        b = self.pin("two","2")
        def read(prev=None,host="codex",agent="a",project="p",sha="1"):
            data=dict(project=project,summary="summary",sha256=sha,shared_memory=pinned_context(self.m))
            return brief_delta(data,host,agent,prev)
        old=read()["receipt"]
        self.assertEqual(read(old),dict(mode="unchanged"))
        for args in [dict(host="workbuddy"),dict(agent="b"),dict(project="q")]:
            self.assertEqual(read(old,**args)["mode"],"full")
        self.assertEqual(read({"scope":old["scope"],"pins":[]})["mode"],"full")
        changed=read(old,sha="2")
        self.assertEqual(changed["summary"],"summary")
        self.assertFalse(changed["shared_memory"])
        self.m.append_event("user","discard","fact",{},entry_id=a)
        c=self.pin("three","3")
        result=read(old)
        self.assertEqual(result["removed"],[a])
        self.assertEqual([r["id"] for r in result["shared_memory"]],[c])
        self.assertNotIn("summary",result)
        self.assertIn(b,result["receipt"]["pins"])
        self.assertEqual(read(result["receipt"]),dict(mode="unchanged"))
