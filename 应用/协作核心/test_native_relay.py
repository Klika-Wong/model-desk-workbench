"""Exercise real V6 task/turn storage in a temporary workspace. Never open a client."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import native_relay as relay
from project_connector import Exchange
from task_dialogue import Turn
from v6_store import V6Store


class Continuation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        override = patch.object(relay, "registry", return_value=self.folder/"profile"/"relay.db")
        override.start()
        self.addCleanup(override.stop)
        self.store, self.data = self.make("pine")

    def make(self, name, title="晨间清单"):
        root = self.folder/name
        root.mkdir()
        (root/"file.txt").write_text("demo", encoding="utf8")
        task = Exchange(root).enqueue(title, "check", ["file.txt"], ["check"])["id"]
        return V6Store(root), dict(project=str(root), task_id=task, source="codex", client="workbuddy")

    def turn(self, answer, status="completed", other=None):
        store, data = other or (self.store, self.data)
        turn = Turn(store, data["task_id"], "codex", "model", "下一步", {})
        turn.bind("session")
        turn.visible(answer)
        turn.finish(status)
        return turn.id

    def action(self, action, other=None):
        store, data = other or (self.store, self.data)
        status = relay.manage(store, dict(data, action="status"))
        return relay.manage(store, dict(data, action=action, revision=status["revision"]))

    def read(self, anchor="继续"):
        return relay.resume("workbuddy", anchor)

    def test_no_grant_then_restart_latest_only_and_read_only(self):
        self.turn("A1")
        self.assertEqual(self.read()["state"], "none")
        self.action("share")
        self.turn("A2 `" + str(self.store.project) + "`")
        self.store = V6Store(self.store.project)
        paths = [self.store.path, relay.registry(), self.store.directory/"exchange.sqlite3"]
        before = [p.read_bytes() for p in paths]
        for anchor in ("继续", "resume", "晨间清单"):
            self.assertEqual(self.read(anchor)["items"][0]["answer"], "A2 当前工作区")
        self.assertEqual(before, [p.read_bytes() for p in paths])
        self.assertEqual(relay.resume("antigravity", "继续")["state"], "none")

    def test_archive_reopen_restore_once_and_revoke(self):
        self.turn("A1")
        old = self.action("share")
        self.action("archive")
        self.assertEqual(self.read()["state"], "none")
        self.store = V6Store(self.store.project)
        with self.assertRaises(ValueError):
            relay.manage(self.store, dict(self.data, action="restore", revision=old["revision"]))
        self.action("restore")
        self.assertEqual(len(self.read()["items"]), 1)
        self.action("revoke")
        self.assertEqual(self.read()["state"], "none")
        self.assertEqual(relay.grants("workbuddy"), {})

    def test_natural_anchor_and_interrupted_list(self):
        self.turn("A1")
        self.action("share")
        for anchor in ("继续晨间清单", "继续上次晨间清单", "继续〈晨间清单〉",
                       "resume 晨间清单", "Resume   晨间清单"):
            out = self.read(anchor)
            self.assertEqual(out["state"], "ready")
            self.assertEqual(out["items"][0]["answer"], "A1")
        self.assertEqual(self.read("list interrupted")["state"], "none")
        self.turn("partial", "unknown")
        out = self.read("哪些对话中断了")
        self.assertEqual(out["state"], "interrupted")
        self.assertEqual(out["items"], [])
        self.assertEqual(out["candidates"][0]["title"], "晨间清单")
        out = self.read("list interrupted")
        self.assertEqual(out["state"], "interrupted")
        self.assertEqual(out["candidates"][0]["workspace"], "pine")
        self.assertNotIn("partial", str(out))
        self.assertEqual(set(out["candidates"][0]), {"workspace", "title", "source"})
        self.action("revoke")
        self.assertEqual(self.read("list interrupted")["state"], "none")

    def test_interrupted_list_checks_binding_and_status(self):
        self.turn("completed")
        self.action("share")
        event = self.turn("不要共享")
        for status in ("completed", "running", "pending", "interrupted"):
            with self.store.connect(write=True) as db:
                db.execute("UPDATE task_dialogue_turns SET status=? WHERE id=?", (status, event))
            expected = "interrupted" if status == "interrupted" else "none"
            self.assertEqual(self.read("list interrupted")["state"], expected)
        with self.store.connect(write=True) as db:
            db.execute("UPDATE task_dialogue_turns SET native='other' WHERE status='interrupted'")
        self.assertEqual(self.read("list interrupted")["state"], "none")

    def test_exact_title_with_prefix_cannot_silently_switch_tasks(self):
        other = self.make("birch", "继续晨间清单")
        self.turn("B1", other=other)
        self.action("share", other)
        self.assertEqual(self.read("继续晨间清单")["items"][0]["answer"], "B1")
        self.turn("A1")
        self.action("share")
        result = self.read("继续晨间清单")
        self.assertEqual(result["state"], "choose")
        self.assertEqual(result["items"], [])
        self.assertEqual(len(result["choices"]), 2)

    def test_same_title_shows_labels_only(self):
        other = self.make("birch")
        self.turn("A1")
        self.turn("B1", other=other)
        self.action("share")
        self.assertNotIn("birch", str(self.read()))
        self.action("share", other)
        self.assertEqual(self.read()["state"], "choose")
        self.assertEqual(self.read()["items"], [])
        self.assertEqual(self.read("birch / 晨间清单 / codex")["items"][0]["answer"], "B1")

    def test_sensitive_or_interrupted_never_falls_back(self):
        self.turn("old marker")
        self.action("share")
        self.turn("不要共享 private-marker")
        self.assertEqual(self.read()["state"], "withheld")
        self.assertEqual(self.action("preview")["preview"]["state"], "withheld")
        self.assertNotIn("marker", str(self.action("preview")))
        self.assertNotIn("marker", str(self.read()))
        self.assertNotIn(b"private-marker", relay.registry().read_bytes())
        self.turn("partial", "unknown")
        self.assertEqual(self.read()["state"], "unknown")
        self.assertEqual(self.read()["items"], [])

    def test_revoked_while_reading(self):
        self.turn("A1")
        self.action("share")
        original = relay.inspect
        def drop(*args):
            value = original(*args)
            self.action("revoke")
            return value
        with patch.object(relay, "inspect", side_effect=drop):
            self.assertEqual(self.read()["items"], [])

    def test_native_binding_change_and_restore_guard(self):
        self.turn("A1")
        self.action("share")
        self.action("archive")
        with self.store.connect(write=True) as db:
            db.execute("UPDATE task_dialogue_turns SET native='different'")
        with self.assertRaises(ValueError):
            self.action("restore")
        self.assertEqual(self.read()["state"], "none")

    def test_drive_case_and_subdirectories(self):
        root = r"D:\Demo\Pine"
        self.assertEqual(relay.redact(r"`d:\Demo\Pine`", root), "当前工作区")
        for text in [r"`D:\Demo\Pine2`", r"`D:\Demo\Pine\a`", r"`D:\Demo\Pine`/a", "不要共享"]:
            self.assertIsNone(relay.redact(text, root))

    def test_untrusted_scope(self):
        for change in [dict(task_id="../bad"), dict(project="other"), dict(client="codex"), dict(answer="foreign")]:
            with self.assertRaises(ValueError):
                relay.manage(self.store, dict(self.data, **change, action="share", revision=""))
