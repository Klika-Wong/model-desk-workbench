from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from folder_intake import Choice, Intake, Scope
from memory_flow import MemoryFlowError
from shared_memory import pinned_context
from v6_store import V6Store


class PlatformTest(unittest.TestCase):
    def test_unsupported_platform_does_not_infer_missing_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            scope = Scope(root, (root,), "1", "project:1", "private", "notes", frozenset({".md"}), True)
            scan = Intake(lambda: scope, lambda: self.fail("no history read expected"))
            with patch("folder_intake.os", name="unsupported") as platform:
                platform.name = "nt"
                self.assertEqual(scan.preview(), dict(available=False, reason="unsupported_platform",
                                                       baseline=None, items=[], skipped=[]))


@unittest.skipUnless(os.name == "posix", "requires POSIX descriptor traversal")
class IntakeTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "project"
        self.notes = self.root / "notes"
        self.notes.mkdir(parents=True)
        self.path = self.notes / "first.md"
        self.scope = Scope(self.root, (self.root, self.notes / "offline"), "1", "project:1",
                           "private", "notes", frozenset({".md", ".mdc"}), True)
        self.scan = Intake(lambda: self.scope, lambda: self.store.memory._load_events() if self.store else ())
        self.store = None

    def setup_store(self):
        settings = self.root / ".workbench-memory" / "settings.json"
        settings.parent.mkdir()
        settings.write_text('{"version_control":"none"}')
        self.store = V6Store(self.root)
        return self.store.memory

    def rows(self):
        report = self.scan.preview()
        self.assertTrue(report["available"])
        return report["items"]

    def select(self, kind="fact"):
        return {row["id"]: Choice(kind) for row in self.rows()}

    def test_excluded_paths_never_opened(self):
        self.path.write_text("# 偏好\nOnly accepted text")
        for name in ("offline", ".git", "junction", "secrets"):
            (self.notes / name).mkdir()
            (self.notes / name / "forbidden.md").write_text("forbidden")
        external = self.base / "external"
        external.mkdir()
        (external / "external.md").write_text("never")
        (self.notes / "link").symlink_to(external, target_is_directory=True)
        (self.notes / "link.md").symlink_to(external / "external.md")
        os.link(external / "external.md", self.notes / "hard.md")
        (self.notes / "asset.png").write_text("never")
        (self.notes / "too-large.md").write_bytes(b"0" * (1024 * 1024 + 1))
        (self.notes / "credential.md").write_text("# private\npassword = EXAMPLE_VALUE")
        real_open, real_stat = os.open, os.stat
        opened = []

        def trace(name, *args, **kwargs):
            opened.append(str(name))
            return real_open(name, *args, **kwargs)

        def junction(name, *args, **kwargs):
            if name == "junction":
                return SimpleNamespace(st_mode=0o40755, st_file_attributes=0x400)
            return real_stat(name, *args, **kwargs)

        with patch("os.open", trace), patch("os.stat", junction), \
                patch("shared_memory.discover", side_effect=AssertionError), \
                patch("shared_memory.codex_summaries", side_effect=AssertionError), \
                patch("shared_memory.claude_directory", side_effect=AssertionError):
            report = self.scan.preview()
        self.assertIn("first.md", opened)
        self.assertFalse(set(opened) & {"external", "external.md", "offline", ".git", "junction",
                                       "link", "link.md", "hard.md", "asset.png", "secrets", "forbidden.md"})
        self.assertEqual(report["baseline"], "未建立基线")
        self.assertEqual(len(report["items"]), 1)
        self.assertEqual(report["items"][0]["suggestion"], "preference")
        self.assertEqual(len(report["skipped"]), 10)
        self.assertNotIn("Only accepted", str(report))
        self.assertNotIn("EXAMPLE_VALUE", str(report))
        self.assertFalse((self.root / ".workbench").exists())
        self.assertFalse((self.root / ".workbench-memory").exists())
        self.scan.cancel()
        with patch('os.stat', junction):
            self.assertEqual(len(self.rows()), 1)

    def test_scope_change_revoke_offline_and_reconnect(self):
        self.path.write_text("initial")
        memory = self.setup_store()
        batch = self.select()
        original = self.scope
        for current in (None, replace(original, registered=(self.root,)), replace(original, revision="2"),
                        replace(original, extensions=frozenset({".mdc"}))):
            self.scope = current
            with self.assertRaises(PermissionError):
                self.scan.submit(self.store, batch)
            with patch("os.scandir", side_effect=AssertionError):
                self.assertFalse(self.scan.preview()["available"])
        self.scope = original
        self.root.rename(self.base / "away")
        self.assertFalse(self.scan.preview()["available"])
        (self.base / "away").rename(self.root)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(memory._load_events(), [])
        for folder in ("", ".", "../outside", "notes/offline", "notes/OFFLINE/nested", ".git"):
            with self.assertRaises(ValueError):
                replace(original, folder=folder)

    def test_candidate_only_partial_replay_and_old_desktop(self):
        self.path.write_text("# 规则\nOne\n# 决策\nTwo\n# 偏好\nThree")
        memory = self.setup_store()
        rows = self.rows()
        self.assertEqual([r["suggestion"] for r in rows], [None, "decision", "preference"])
        first = {rows[0]["id"]: Choice("fact")}
        for kind in ("", "final"):
            with self.assertRaises(ValueError):
                self.scan.submit(self.store, {rows[0]["id"]: Choice(kind)})
        self.assertEqual(self.scan.submit(self.store, first)["proposed"], 1)
        self.assertEqual(self.scan.submit(self.store, first)["duplicate"], 1)
        self.assertEqual(len(self.rows()), 2)
        two, three = self.rows()
        self.scan.submit(self.store, {two["id"]: Choice(), three["id"]: Choice("lesson")})
        self.assertEqual(self.rows(), [])
        self.assertEqual(memory.query(stage="active")["total"], 0)
        self.assertEqual(pinned_context(memory), [])
        entries = memory.query(stage="candidate")["entries"]
        self.assertEqual({e["kind"] for e in entries}, {"decision", "fact", "lesson"})
        decision = next(e["id"] for e in entries if e["kind"] == "decision")
        with self.assertRaises(MemoryFlowError):
            memory.append_event("user", "confirm", "decision", {}, entry_id=decision)
        for kind in ("fact", "lesson"):
            self.store.memory_mutate(dict(action="propose", text="manual", kind=kind, response="compact"),
                                     authenticated=True)
        self.assertEqual(memory.query(stage="active")["total"], 2)

    def test_merge_move_and_confirmed_loss(self):
        self.path.write_text("# Mood\nClear")
        second = self.notes / "two.mdc"
        second.write_text(self.path.read_text())
        memory = self.setup_store()
        result = self.scan.submit(self.store, self.select())
        self.assertEqual((result["proposed"], result["sources"]), (1, 1))
        entry, = memory.query(stage="candidate")["entries"]
        self.assertEqual(len(entry["payload"]["agent_sources"]), 2)
        memory.append_event("user", "confirm", "fact", {}, entry_id=entry["id"])
        if hasattr(second.stat(), "st_birthtime_ns"):
            second = second.rename(self.notes / "moved.md")
            row, = self.rows()
            self.assertEqual(row["change"], "moved")
            self.scan.submit(self.store, {row["id"]: Choice()})
        for path, stage in ((self.path, "active"), (second, "needs_review")):
            path.unlink()
            row, = self.rows()
            self.assertEqual(row["change"], "missing")
            with self.assertRaises(ValueError):
                self.scan.submit(self.store, {row["id"]: Choice()})
            self.scan.submit(self.store, {row["id"]: Choice(confirm_missing=True)})
            self.assertEqual([e["id"] for e in memory.query(stage=stage)["entries"]], [entry["id"]])
        self.assertEqual(self.rows(), [])

    def test_revision_converges_on_an_independently_supported_candidate(self):
        memory = self.setup_store()
        self.path.write_text("# Mood\nBright")
        (self.notes / "two.md").write_text("# Mood\nCloudy")
        self.assertEqual(self.scan.submit(self.store, self.select())["proposed"], 2)
        entries = {e["body"]: e["id"] for e in memory.query(stage="candidate")["entries"]}
        self.path.write_text("# Mood\nCloudy")
        batch = self.select()
        self.assertEqual(self.scan.submit(self.store, batch), dict(proposed=0, sources=1, duplicate=0))
        self.assertEqual(self.scan.submit(self.store, batch)["duplicate"], 1)
        cloudy, = (e for e in memory.query(stage="candidate")["entries"] if e["body"] == "Cloudy")
        self.assertEqual(cloudy["id"], entries["Cloudy"])
        self.assertEqual(cloudy["payload"]["intake"]["previous_entry"], entries["Bright"])
        self.assertEqual({s["path"] for s in cloudy["payload"]["agent_sources"]},
                         {"notes/first.md", "notes/two.md"})
        self.assertEqual(self.rows(), [])
        self.path.write_text("# Mood\nBright")
        self.assertEqual(self.scan.submit(self.store, self.select())["proposed"], 1)
        self.assertEqual(len(memory.get_entry(cloudy["id"])["payload"]["agent_sources"]), 1)

    def test_semantic_isolation(self):
        memory = self.setup_store()
        choices = [Choice("fact"), Choice("lesson"), Choice("fact", period="2026"),
                   Choice("fact", subject="episode"), Choice("fact", condition="winter")]
        for i in range(len(choices)):
            (self.notes / f"{i}.md").write_text("# Mood\nClear")
        self.scan.submit(self.store, {row["id"]: c for row, c in zip(self.rows(), choices)})
        self.assertEqual(memory.query(stage="candidate")["total"], len(choices))
        self.scope = replace(self.scope, policy="other")
        self.scan = Intake(lambda: self.scope, memory._load_events)
        self.assertEqual(self.scan.submit(self.store, self.select())["proposed"], 1)

    def test_changed_file_same_text_replaced_and_ambiguous(self):
        self.path.write_text("# Same\nA\n# Same\nB")
        memory = self.setup_store()
        batch = self.select()
        new = self.notes / "other.md"
        new.write_text(self.path.read_text())
        new.replace(self.path)
        with self.assertRaises(ValueError):
            self.scan.submit(self.store, batch)
        self.scan.submit(self.store, self.select())
        for text in ("# Same\nB\n# Same\nA", "# Renamed\nA\n# Same\nB"):
            self.path.write_text(text)
            self.assertTrue(all(r["change"] == "review" for r in self.rows()))
            with self.assertRaises(ValueError):
                self.scan.submit(self.store, self.select())
        self.assertEqual(memory.query(stage="candidate")["total"], 2)

    def test_single_change_return_to_a_and_rejection(self):
        memory = self.setup_store()
        for body, expected in (("A", 2), ("B", 1), ("A", 1)):
            self.path.write_text(f"# Mood\n{body}\n# Other\nConstant")
            self.assertEqual(self.scan.submit(self.store, self.select())["proposed"], expected)
        entries = memory.query(stage="candidate")["entries"]
        self.assertEqual(len(entries), 4)
        a = [e for e in entries if e["body"] == "A"]
        self.assertEqual(len(a), 2)
        latest = next(e for e in a if "previous_import" in e["payload"])
        memory.append_event("user", "reject", "fact", {}, entry_id=latest["id"])
        self.assertEqual(self.rows(), [])
        self.assertEqual(memory.get_entry(latest["id"])["stage"], "rejected")

    def test_interruption_after_append_and_rejected_file(self):
        self.path.write_text("One")
        second = self.notes / "next.md"
        second.write_text("Two")
        memory = self.setup_store()
        batch = self.select()
        append = memory.append_event

        def stop(*args, **kwargs):
            append(*args, **kwargs)
            raise InterruptedError()

        with patch.object(memory, "append_event", stop), self.assertRaises(InterruptedError):
            self.scan.submit(self.store, batch)
        self.assertEqual(len(self.scan.plan), 2)
        retry = self.scan.submit(self.store, batch)
        self.assertEqual((retry["duplicate"], retry["proposed"]), (1, 1))
        self.assertEqual(memory.query(stage="candidate")["total"], 2)
        second.write_text("password = EXAMPLE_VALUE")
        self.path.write_text("changed")
        row, = self.rows()
        self.assertEqual(row["change"], "changed")
        self.assertEqual(row["path"], "notes/first.md")
        batch = {row["id"]: Choice("fact")}
        with patch.object(memory, "append_event", stop), self.assertRaises(InterruptedError):
            self.scan.submit(self.store, batch)
        self.assertEqual(self.scan.submit(self.store, batch)["proposed"], 1)
        self.assertEqual(self.rows(), [])
        self.assertNotIn("EXAMPLE_VALUE", json.dumps(memory._load_events()))

    def test_two_windows_and_default_read_only(self):
        self.path.write_text("One")
        memory = self.setup_store()
        other = Intake(lambda: self.scope, memory._load_events)
        token = other.preview()["items"][0]["id"]
        self.scan.submit(self.store, self.select())
        with self.assertRaises(ValueError):
            other.submit(self.store, {token: Choice("fact")})
        self.path.write_text("Two")
        self.scope = replace(self.scope, allow_candidates=False)
        self.scan = Intake(lambda: self.scope, memory._load_events)
        with self.assertRaises(PermissionError):
            self.scan.submit(self.store, self.select())
        self.assertEqual(memory.query(stage="candidate")["total"], 1)

    def test_retired_before_interruption_cannot_restore_old_approval(self):
        self.path.write_text("A")
        memory = self.setup_store()
        self.scan.submit(self.store, self.select())
        eid = memory.query(stage="candidate")["entries"][0]["id"]
        memory.append_event("user", "confirm", "fact", {}, entry_id=eid)
        self.path.write_text("B")
        batch = self.select()
        append = memory.append_event

        def fail(*args, **kwargs):
            append(*args, **kwargs)
            raise InterruptedError()

        with patch.object(memory, "append_event", fail), self.assertRaises(InterruptedError):
            self.scan.submit(self.store, batch)
        self.path.write_text("A")
        self.assertEqual(self.scan.submit(self.store, self.select())["proposed"], 1)
        self.assertEqual(memory.query(stage="active")["total"], 0)
        self.assertEqual(memory.query(stage="needs_review")["entries"][0]["id"], eid)
        self.assertEqual(memory.query(stage="candidate")["total"], 1)
