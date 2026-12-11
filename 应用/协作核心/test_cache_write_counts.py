"""Native cache writes stay separate from reads and from the original call receipt."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from history_retention import task_cache
from task_dialogue import Turn, rows
from v6_runner import StreamingExecutor, _spawn
from v6_store import V6Store


class CacheWriteTests(unittest.TestCase):
    def test_opencode_step_ids_deduplicate_and_partial_counts_stay_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            for last, expected in [({"write": 0}, 11), ({"write": 3}, 14), ({}, None)]:
                seq=[("a", {"write":11}), ("a", {"write":11}), ("b", last)]
                events=[dict(type="step_finish",part=dict(id=k, tokens={"cache":v})) for k,v in seq]
                code="print("+repr("\n".join(json.dumps(e) for e in events))+")"
                def spawn(_args,cwd,env):
                    return _spawn([sys.executable, "-c", code],cwd,env)
                with patch("stage_executors.resolve_opencode_cli", return_value="local"), \
                     patch("stage_executors.mss.build_switch_spec", return_value={"cli_args":[]}), \
                     patch("v6_runner._spawn",side_effect=spawn):
                    result=StreamingExecutor()(dict(host="opencode",model="test",effort="default"),
                        Path(folder),"test",lambda *_:None,threading.Event(),prepared_context=True)
                self.assertEqual(result["usage"]["cache_write_tokens"],expected)

    def test_supplement_preserves_original_and_unknown_mixed_total(self):
        with tempfile.TemporaryDirectory() as folder:
            store=V6Store(Path(folder))
            def turn(usage):
                t=Turn(store,"fixture-task","claude","model","question",{})
                t.bind("native")
                t.finish("completed",usage)
                return t
            first=turn({"input_tokens":2})
            cid="dialog-"+first.id
            store.ledger.begin(cid,dict(task_id="fixture-task",phase="plan",attempt=1,agent="claude",
                                        model="model",usage_profile="v6-native-stream"))
            original=store.ledger.finish(cid,"completed",4,[])["result"]
            self.assertTrue(store.ledger.record_dialogue_cache_write(cid,"claude",0))
            self.assertFalse(store.ledger.record_dialogue_cache_write(cid,"claude",0))
            with self.assertRaises(ValueError):
                store.ledger.record_dialogue_cache_write(cid,"claude",1)
            self.assertEqual(store.ledger.get(cid)["result"],original)
            self.assertEqual(rows(store,"fixture-task","claude")[0]["usage"]["cache_write_tokens"],0)
            self.assertEqual(task_cache(store)["items"][0]["cache_write_tokens"],0)
            turn({"cache_write_tokens":12})
            self.assertEqual(task_cache(store)["items"][0]["cache_write_tokens"],12)
            turn({})
            self.assertIsNone(task_cache(store)["items"][0]["cache_write_tokens"])


if __name__=="__main__":
    unittest.main()

