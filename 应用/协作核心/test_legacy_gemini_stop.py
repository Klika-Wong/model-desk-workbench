"""Cancellation of the legacy Qt Gemini stage with a quiet real process tree."""
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

import test_desktop_stages as desktop
from call_ledger import CallLedger
from stage_controller import StageController


@unittest.skipUnless(os.name == "nt", "checks Windows process handles")
class QuietGeminiTests(unittest.TestCase):
    def exercise_stop(self, catalog):
        import win32api
        import win32event
        fixture = desktop.DesktopStageTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        root, panel, app = fixture.root, fixture.panel, fixture.app
        cli = root / "quiet.py"
        cli.write_text(
            "import os, subprocess, sys, time\n"
            "from pathlib import Path\n"
            "if '--list-models' in sys.argv and not Path('slow-catalog').exists():\n"
            "    print('fixture (local)'); sys.exit(0)\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(3)'])\n"
            "Path('pids.tmp').write_text(f'{os.getpid()} {child.pid}')\n"
            "Path('pids.tmp').rename('ready')\n"
            "time.sleep(3)\n", encoding="utf-8")
        if catalog:
            (root / "slow-catalog").touch()
        StageController(root).create_goal("goal", "quiet", [dict(
            stage_id="s1", title="silent stage", executor="gemini", model="fixture",
            effort="default", prompt="x" * 131072, expected_artifacts=[])])
        panel.refresh_all()

        def wait_for(condition):
            deadline = time.monotonic() + 9
            while not condition():
                app.processEvents()
                if time.monotonic() > deadline:
                    self.fail("timed out waiting for fixture or worker")
                time.sleep(.005)

        with patch("harness_keys.settings_dir", return_value=root), \
             patch("cli_dialogue.executable", return_value=[sys.executable, str(cli)]), \
             patch("panels_stages.evaluate_dispatch", return_value={"allow": True}), \
             patch.object(desktop.QInputDialog, "getMultiLineText", return_value=("stop", True)):
            panel.actions["运行就绪阶段"][0].click()
            try:
                wait_for(lambda: (root / "ready").exists() or panel.job is None)
                self.assertTrue((root / "ready").exists(), panel.status.text() + panel.output.toPlainText()[:500])
                handles = []
                for pid in (root / "ready").read_text().split():
                    handle = win32api.OpenProcess(0x100000, False, int(pid))
                    self.addCleanup(handle.Close)
                    handles.append(handle)
                panel.refresh_all()
                stop = panel.actions["取消阶段…"][0]
                self.assertTrue(stop.isEnabled())
                start = time.monotonic()
                stop.click()
                wait_for(lambda: panel.job is None)
                elapsed = time.monotonic() - start
            finally:
                wait_for(lambda: panel.job is None)
        self.assertTrue(all(win32event.WaitForSingleObject(h, 0) == 0 for h in handles))
        reopened = StageController(root)
        reopened.recover_after_restart()
        goal = reopened.get_goal("goal")
        self.assertEqual(goal["stages"][0]["state"], "cancelled")
        self.assertEqual([d["status"] for d in goal["dispatches"]], ["cancelled"])
        self.assertLess(elapsed, 1, f"stop took {elapsed:.3f}s")
        calls = CallLedger(root).export()["calls"]
        self.assertEqual([c["result"]["outcome"] for c in calls], [] if catalog else ["interrupted"])
        print(f"Gemini stop ({'catalog' if catalog else 'model'}): {elapsed:.3f}s")

    def test_quiet_model(self):
        self.exercise_stop(False)

    def test_quiet_catalog(self):
        self.exercise_stop(True)
