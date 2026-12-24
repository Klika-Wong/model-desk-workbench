import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import knowledge_github as github
from knowledge_library import KnowledgeLibrary


class GitHubLibraryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.library = KnowledgeLibrary(self.home)
        self.repo = self.home / "remote.git"
        self.remote = "https://github.com/test-owner/library.git"

    def post(self, action, **args):
        return self.library.dispatch("POST", action, args)

    def test_saving_preferences_and_early_manual_sync_keep_weekly_due_date(self):
        args = dict(folder=str(self.home/"notes"), remote=self.remote, days=7, hour=18)
        self.post("settings", **args)
        with self.library.database() as db:
            cfg = self.library.settings(db)
            # A running weekly schedule, with the next check three days away.
            due = cfg["next"] + 3*86400
            self.library.update(db, cfg | {"next":due})
        self.assertEqual(self.post("settings", **args, model="local-fixture")["config"]["next"], due)
        with patch("knowledge_library.sync", return_value=("fixture", {})):
            self.assertEqual(self.post("sync")["config"]["next"], due)
        with patch("knowledge_library.sync", side_effect=ValueError("fixture offline")), self.assertRaises(ValueError):
            self.post("sync")
        with self.library.database() as db:
            self.assertEqual(self.library.settings(db)["next"], due)

    def test_manual_sync_refuses_outdated_displayed_destination(self):
        args = dict(folder=str(self.home/"notes"), remote=self.remote, days=0)
        cfg = self.post("settings", **args)["config"]
        binding = {k:cfg[k] for k in ("account", "remote", "branch", "folder", "allMarkdown")}
        self.post("settings", **(args | {"remote":"https://github.com/fixture/another"}))
        with patch("knowledge_library.sync", return_value=("unexpected", {})) as transport:
            with self.assertRaisesRegex(ValueError, "同步目标已变化"):
                self.post("sync", expectedBinding=binding)
            transport.assert_not_called()



    def test_weekly_catchup_keeps_weekday_and_settings_reject_stale_version(self):
        from datetime import datetime
        from knowledge_library import next_scheduled_date
        due = datetime(2026, 12, 7, 18).timestamp()
        now = datetime(2026, 12, 16, 12).timestamp()
        self.assertEqual(next_scheduled_date(7, 18, due, now), datetime(2026, 12, 21, 18).timestamp())
        args = dict(folder=str(self.home/"notes"), expectedSettingsVersion=0)
        updated = self.post("settings", **args, model="first")["config"]
        with self.assertRaisesRegex(ValueError,"其他窗口"):
            self.post("settings", **args, model="second")
        current = self.library.local("GET","status",{})["config"]
        self.assertEqual((current["model"],current["settingsVersion"]), ("first",updated["settingsVersion"]))

    def test_login_selects_new_account_without_assuming_first(self):
        ok = subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"")
        with patch.object(github, "accounts", side_effect=[["one"], ["one", "two"]]), patch.object(github, "run", return_value=ok) as runner:
            self.assertEqual(self.post("github/login")["selected"], "two")
            self.assertIn("--browser", runner.call_args.args[0])
            self.assertTrue(runner.call_args.kwargs["interactive"])
        with patch.object(github, "accounts", return_value=["one", "two"]), patch.object(github, "run", return_value=ok):
            self.assertFalse(self.post("github/login")["selected"])

    def test_actual_git_pins_account_for_inspect_fetch_and_push(self):
        subprocess.run(["git","init","--bare","--initial-branch=trunk",str(self.repo)],check=True,capture_output=True)
        env = dict(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="url."+self.repo.as_uri()+".insteadOf",
                   GIT_CONFIG_VALUE_0=github.remote_for("demo-user",self.remote),
                   GIT_ALLOW_PROTOCOL="file")
        with patch.dict(os.environ, env), patch.object(github,"accounts",return_value=["demo-user"]):
            self.assertEqual(self.post("github/branches",account="demo-user",remote=self.remote)["branches"],[])
            self.post("settings",account="demo-user",folder=str(self.home/"notes"),remote=self.remote,branch="trunk")
            self.post("save",title="Round trip",text="local fixture")
            self.assertTrue(self.post("sync")["config"]["revision"])
            self.assertEqual(self.post("github/branches",account="demo-user",remote=self.remote),
                             {"branches":["trunk"],"default":"trunk"})
            with self.assertRaisesRegex(ValueError,"存在的分支"):
                self.post("settings",account="demo-user",folder=str(self.home/"notes"),remote=self.remote,branch="other")
            with self.assertRaisesRegex(ValueError,"先选择"):
                self.post("settings",account="",folder=str(self.home/"notes"),remote=self.remote)
        other = KnowledgeLibrary(self.home/"second")
        self.assertNotIn("demo-user", str(other.local("GET","status",{})))

    def test_expired_account_pauses_schedule_and_unlink_preserves_notes(self):
        args = dict(folder=str(self.home/"notes"),account="one",remote=self.remote,days=1)
        refs = dict(branches=["main"],default="main")
        with patch.object(github,"branches",return_value=refs):
            self.post("settings",**args)
        name = self.post("save",title="Keep",text="content")["path"]
        with patch.object(github,"accounts",return_value=[]), self.assertRaises(ValueError):
            self.post("sync")
        with self.library.database() as db:
            cfg=self.library.settings(db)
            self.assertTrue(cfg["githubNeedsLogin"])
            cfg["next"]=1
            self.library.update(db,cfg)
        with patch.object(github,"require_account",side_effect=AssertionError("scheduled login")):
            self.assertEqual(self.post("scheduled"),{})
        with patch.object(github,"branches",return_value=refs) as probe:
            self.assertFalse(self.post("settings",**args)["config"]["githubNeedsLogin"])
            probe.assert_called_once()
        clean=self.post("settings",folder=args["folder"],account="",remote="",days=0)
        self.assertEqual(clean["config"]["days"],0)
        self.assertTrue((Path(args["folder"])/name).is_file())

    def test_malformed_url_and_permissions_do_not_trigger_login(self):
        with self.assertRaises(ValueError):
            github.remote_for("example","https://example.com/owner/repo")
        with patch.object(github,"accounts",return_value=["first","second"]), patch.object(github,"run") as run:
            with self.assertRaises(github.AuthorizationRequired):
                self.post("github/branches",account="missing",remote=self.remote)
            run.assert_not_called()
        with self.assertRaises(github.AuthorizationRequired):
            github.check_access(b"fatal: Authentication failed")
        github.check_access(b"remote: protected branch hook declined")

