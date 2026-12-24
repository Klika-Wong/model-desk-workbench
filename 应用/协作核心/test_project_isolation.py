"""V6 project task isolation. All projects and hosts are disposable fixtures."""
import json
import unittest
from unittest.mock import Mock
import test_v6_backend as fx
from v6_store import V6Store


class IsolationGate(unittest.TestCase):
    def setUp(self):
        self.f = fx.V6BackendTests()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.store = self.f.store
        self.spec = dict(stages=[fx.stage()], isolate_worktree=False, auto_start=False)

    def lock(self):
        self.store.save_workflow(dict(v6_only_isolated=True))

    def test_legacy_and_reopen(self):
        path = self.store.cards.workflow_file
        old = json.loads(path.read_text("utf8"))
        old.pop("v6_only_isolated",None)
        path.write_text(json.dumps(old),"utf8")
        self.assertFalse(self.store.workflow()["v6_only_isolated"])
        self.lock()
        other = self.f.root.parent/"unrelated"
        other.mkdir()
        self.assertFalse(V6Store(other, hosts_override=fx.HOSTS).workflow()["v6_only_isolated"])
        reopened = V6Store(self.f.root, hosts_override=fx.HOSTS)
        self.assertTrue(reopened.workflow()["v6_only_isolated"])
        reopened.save_workflow(dict(paid_allowed=False))
        self.assertTrue(reopened.workflow()["v6_only_isolated"])
        reopened.save_workflow(dict(v6_only_isolated=False))
        self.assertFalse(self.store.workflow()["v6_only_isolated"])

    def test_policy_validation(self):
        for value in (None, 1, [], "false"):
            with self.assertRaises(ValueError):
                self.store.save_workflow(dict(v6_only_isolated=value))

    def test_api_requires_current_project(self):
        client,_ = self.f.client()
        with client:
            url = "/api/v6/pool/workflow"
            for data in ({},dict(project="wrong")):
                self.assertFalse(client.post(url,json=dict(data,v6_only_isolated=True)).json()["ok"])
            self.assertTrue(client.post(url,json=dict(project=str(self.f.root),v6_only_isolated=True)).json()["ok"])
            self.assertFalse(client.post("/api/v6/runs",json=dict(self.spec,expected_project=str(self.f.root))).json()["ok"])

    def test_old_task_and_auto_review(self):
        executor = Mock()
        mgr = self.f.manager(executor)
        run = mgr.create(self.spec)
        self.lock()
        with self.assertRaisesRegex(ValueError,"隔离"):
            mgr.start(run["run_id"])
        with self.assertRaisesRegex(ValueError,"隔离"):
            mgr.auto_review(run["run_id"],"s1",{})
        executor.assert_not_called()

    def test_recheck_at_dispatch(self):
        run = self.store.create_run(self.spec)
        self.lock()
        executor = Mock()
        import threading
        with self.assertRaisesRegex(ValueError,"隔离"):
            self.f.manager(executor)._call(run,run["stages"][0],"fixture",threading.Event())
        executor.assert_not_called()

    def test_readonly_is_not_isolation(self):
        self.lock()
        for host in ("codex","claude","opencode","gemini","workbuddy","local"):
            with self.assertRaisesRegex(ValueError,"隔离"):
                self.store.create_run(dict(self.spec,stages=[fx.stage(host=host,model="demo",effort=fx.EFFORTS[host][0])],
                           execution_policy=dict(read_only=True,explicit_inputs=True)))
        local=fx.stage(host="local",model="gguf/stories:15m",effort="default")
        run=self.store.create_run(dict(self.spec,stages=[local]))
        self.assertTrue(run["execution_policy"]["process_isolation"])
        self.assertFalse(run["allow_failover"])

    def test_pool_and_dispatch_agree(self):
        self.store.upsert_model(dict(host="codex",model="fixture",default_effort="medium"))
        self.lock()
        entry=next(e for e in self.store.pool()["entries"] if e["model"]=="fixture")
        self.assertFalse(entry["dispatch_allowed"])
        self.assertIn("隔离",entry["reason"])
        self.assertFalse(self.store.gate(host="codex",model="fixture")["allow"])
