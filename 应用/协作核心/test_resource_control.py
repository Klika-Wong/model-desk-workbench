import gc
from pathlib import Path
import tempfile

import unittest
from unittest.mock import patch, Mock
import weakref

from v6_server import WorkbenchService


class ControlTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.a, self.b = self.base / "a", self.base / "b"
        self.a.mkdir()
        self.b.mkdir()
        with patch("workspace_hub.import_desktop_projects"), patch("v6_server.recover_stage_context"):
            self.s = WorkbenchService(self.a, hosts_override={}, sessions_root=self.base / "sessions")
        self.addCleanup(self.s.shutdown)

    def test_release_receipt_policy_and_reload(self):
        s = self.s
        store = s.context(self.b)["store"]
        store.set_value("draft_fixture", {"status": "pending"})
        ref, lock = weakref.ref(store), weakref.ref(store.lock)
        del store
        with self.assertRaises(ValueError):
            s.dispatch("POST","machine/reclaim",{},{"force":True})
        with patch.object(s.resource_monitor, "policy", return_value={"profile":"balanced"}):
            receipt = s.dispatch("POST","machine/reclaim",{}, {})
            self.assertEqual(receipt, dict(reclaimed=1,cache=dict(total=1,protected=1,idle=0,
                                           reclaimed=1,limit=3,ttl_seconds=900)))
            self.assertEqual(s.dispatch("POST","machine/reclaim",{}, {})["reclaimed"],0)
        gc.collect()
        self.assertIsNone(ref())
        self.assertIsNone(lock())
        have_index = (next(p for p in self.b.iterdir() if (p / "events").is_dir()) / ".git/index").is_file()
        with patch("memory_flow.MemoryFlow._git_commit") as commit:
            reopened = s.context(self.b)["store"]
            if have_index:
                commit.assert_not_called()
            self.assertEqual(reopened.get_value("draft_fixture"), {"status":"pending"})
            reopened.memory._version_control_commit("write after resume")
            commit.assert_called_with("write after resume")

    def test_pressure_maintenance_and_cheap_reads(self):
        s = self.s
        s.context(self.b)
        with patch.object(s.resource_monitor,"snapshot",side_effect=AssertionError):
            for profile, expected in (("balanced",(3,900)),("economy",(1,300)),("constrained",(0,0))):
                with patch.object(s.resource_monitor,"policy",return_value=dict(profile=profile)):
                    self.assertEqual(s.dispatch("GET","machine/policy",{}, {})["profile"],profile)
                    self.assertEqual(tuple(s.cache_policy().values()),expected)
                    stop = Mock()
                    stop.wait.side_effect = [False, True]
                    s.maintain_resources(stop)
                    self.assertEqual(len(s.projects),1 if profile == "constrained" else 2)
        self.assertEqual(s.resource_snapshot()["cache"]["reclaimed"],1)
