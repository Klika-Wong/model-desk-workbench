"""Offline assertions at the run, retry, review, router, and outgoing message boundaries."""
import json
from unittest.mock import patch
import unittest
import httpx

import test_v6_backend as fixture
from task_policy import policy
from v6_runner import StreamingExecutor


class InputScopeTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixture.V6BackendTests()
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.store = self.fx.store
        self.seen = []

    def submit(self, manager, stage=None, **changes):
        return manager.create(dict(stages=[stage or fixture.stage()], isolate_worktree=False,
                                   execution_policy={"explicit_inputs": True}, allow_failover=True) | changes)["run_id"]

    def test_minimal_scope_keeps_attachment_excludes_automatic_data(self):
        def execute(*args, **kw):
            self.seen.append(args[2])
            return fixture.fake_runner(*args, **kw)
        mgr = self.fx.manager(execute)
        block = self.store.archive.capture("example-selected-block")
        with patch("shared_memory.pinned_context", side_effect=AssertionError("memory read")), \
                patch("v6_runner.resolve_effective_rules", side_effect=AssertionError("rule read")):
            rid = self.submit(mgr, fixture.stage(context_block_ids=[block["id"]]))
            run = mgr.wait(rid)
        self.assertEqual(run["state"], "submitted")
        self.assertFalse(run["allow_failover"])
        self.assertEqual(len(self.seen), 1)
        self.assertIn("example-selected-block", self.seen[0])
        self.assertNotIn("工作区配置与来源", self.seen[0])
        audit = run["stages"][0]["input_audit"]
        self.assertTrue(audit["explicit_inputs"])
        self.assertEqual(audit["rules"], [])
        self.assertNotIn("shared_memory", audit)
        self.assertTrue(self.store.run_summaries()[0]["execution_policy"]["explicit_inputs"])
        with self.assertRaisesRegex(ValueError, "手动验收"):
            mgr.auto_review(rid, "s1", {})
        self.assertEqual(len(self.seen), 1)
        mgr.verdict(rid, "s1", {"action": "accept"})
        self.assertEqual(self.store.get_run(rid)["state"], "accepted")

    def test_default_retains_pins_and_rules(self):
        def execute(*args, **kw):
            self.seen.append(args[2])
            return fixture.fake_runner(*args, **kw)
        mgr = self.fx.manager(execute)
        with patch("shared_memory.pinned_context", return_value=[{"id":"demo","title":"automatic-pin"}]):
            run = mgr.wait(self.submit(mgr, execution_policy={}))
        self.assertEqual(run["state"], "submitted")
        self.assertIn("automatic-pin", self.seen[0])
        self.assertIn("工作区配置与来源", self.seen[0])

    def test_retry_sends_new_note_without_prior_output_or_error(self):
        def execute(*args, **kw):
            self.seen.append(args[2])
            if len(self.seen) == 1:
                return dict(ok=False, output="prior-reply-fixture", error="prior-error-fixture", usage={})
            return fixture.fake_runner(*args, **kw)
        mgr = self.fx.manager(execute)
        rid = self.submit(mgr)
        mgr.wait(rid)
        mgr.recover(rid,"s1",dict(action="retry",expected_attempt=1,notes="fresh-note"))
        run = mgr.wait(rid)
        self.assertEqual(run["state"],"submitted")
        self.assertIn("fresh-note",self.seen[1])
        self.assertNotIn("prior-",self.seen[1])

    def test_failover_refused_on_start_and_quota_exhaustion(self):
        self.store.upsert_model(dict(id="first",host="codex",model="gpt-6-astra",enabled=True,priority=100))
        self.store.upsert_model(dict(id="second",host="opencode",model="other/model",enabled=True,priority=90))
        def execute(selection,*args, **kw):
            self.seen.append(selection["host"])
            return dict(ok=False,error="quota exceeded",output="",usage={})
        mgr = self.fx.manager(execute)
        rid = self.submit(mgr,auto_start=False)
        with self.assertRaisesRegex(ValueError,"不能自动切换"):
            mgr.start(rid,allow_failover=True)
        mgr.start(rid)
        run = mgr.wait(rid)
        self.assertFalse(run["allow_failover"])
        self.assertEqual(self.seen,["codex"])

    def test_local_outgoing_body_with_no_automatic_context(self):
        def respond(request):
            self.seen.append(json.loads(request.content))
            return httpx.Response(200,json={"response":"ok"})
        original = httpx.AsyncClient
        def client(**kwargs):
            return original(transport=httpx.MockTransport(respond),**kwargs)
        mgr = self.fx.manager(StreamingExecutor())
        with patch("httpx.AsyncClient", side_effect=client), \
                patch("shared_memory.pinned_context",side_effect=AssertionError("implicit memory")):
            rid = self.submit(mgr,fixture.stage(host="local",model="ds7b-fast:latest",effort="default",prompt="fixture-only"))
            run = mgr.wait(rid)
        self.assertEqual(run["state"], "submitted",run["stages"][0]["error"][:120])
        self.assertEqual(self.seen,[dict(model="ds7b-fast:latest",prompt="fixture-only\n\n预期产物：[]",stream=False)])

    def test_scope_type_is_strict(self):
        for invalid in [1, "true", {}, None]:
            with self.assertRaises(ValueError):
                policy({"explicit_inputs":invalid})
