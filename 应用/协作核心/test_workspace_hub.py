import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlparse

from opencode_observer import observe
from v6_store import V6Store
from workspace_hub import mount, sources, source_files, source_read, document, overview


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / "home"
        self.project = Path(self.temp.name) / "workspace"
        self.library = Path(self.temp.name) / "library"
        for p in (self.home, self.project, self.library):
            p.mkdir()
        self.store = V6Store(self.project, hosts_override={})

    def test_upgraded_directory_can_be_unmounted_permanently(self):
        from workspace_hub import import_desktop_projects
        from worktree_runner import load_workspace_roots, remove_workspace_root
        desktop = self.project / "desktop"
        desktop.mkdir()
        (desktop / "workspace.json").write_text(json.dumps({"projects": [
            {"path": str(self.library), "name": "Imported"}, {"path": str(self.library)},
            {"path": str(self.home / "missing")}]}), encoding="utf-8")
        import_desktop_projects(self.store)
        self.assertEqual(load_workspace_roots(self.project)[1:], [{"path": str(self.library), "name": "Imported"}])
        remove_workspace_root(self.project, self.library)
        import_desktop_projects(self.store)
        self.assertEqual([r["path"] for r in load_workspace_roots(self.project)], [str(self.project)])

    def test_reference_and_document_are_workspace_owned_and_idempotent(self):
        original = self.library / "guide.md"
        original.write_text("# Original\n", encoding="utf-8")
        context = self.project / "PROJECT_CONTEXT.md"
        context.write_text("# User project\nHuman decisions stay here.\n", encoding="utf-8")
        mount(self.home, self.project, self.library)
        mount(self.home, self.project, self.library)
        self.assertEqual(len(sources(self.home, self.project)), 1)
        document(self.home, self.store, write=True)
        result = document(self.home, self.store, write=True)
        self.assertEqual(result["content"].count("<!-- workbench:begin -->"), 1)
        self.assertIn("Human decisions stay here.", result["content"])
        self.assertTrue((self.project / ".workbench/mounts.json").is_file())
        self.assertFalse((self.home / ".workbench/mounts.json").exists())
        self.assertFalse((self.project / "guide.md").exists())
        self.assertEqual(original.read_text(), "# Original\n")
        self.assertEqual(overview(self.home, self.store)["runtime_paths"]["memory"], str(self.project / ".workbench-memory"))
        cfg = json.loads((self.project / ".opencode/opencode.json").read_text(encoding="utf-8"))
        self.assertEqual(len(cfg["references"]), 1)
        self.assertEqual(next(iter(cfg["references"].values()))["path"], str(self.library))

    def test_native_reference_preserves_other_config_and_jsonc(self):
        folder = self.project / ".opencode"
        folder.mkdir()
        config = folder / "opencode.json"
        config.write_text(json.dumps(dict(model="provider/model", references=dict(existing=dict(path="../keep")))), encoding="utf-8")
        mount(self.home, self.project, self.library)
        result = json.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(result["model"], "provider/model")
        self.assertIn("existing", result["references"])
        comments = folder / "opencode.jsonc"
        comments.write_text('{// user comment\n"model":"provider/custom"}', encoding="utf-8")
        before = comments.read_bytes()
        result = mount(self.home, self.project, self.library)
        self.assertEqual(result[0]["native_status"], "merge_required")
        self.assertEqual(comments.read_bytes(), before)

    def test_source_preview_and_paths_respect_registered_boundaries(self):
        (self.library / "note.md").write_text("# Hello", encoding="utf-8")
        (self.library / "human.md").write_text("---\nagent_read: forbidden\n---\nPRIVATE_SENTINEL", encoding="utf-8")
        sid = mount(self.home, self.project, self.library)[0]["id"]
        listing = source_files(self.home, self.project, sid)
        self.assertEqual(len(listing["entries"]), 2)
        self.assertEqual(source_read(self.home, self.project, sid, "note.md")["content"], "# Hello")
        self.assertNotIn("PRIVATE_SENTINEL", source_read(self.home, self.project, sid, "human.md")["content"])
        with self.assertRaises(ValueError):
            source_read(self.home, self.project, sid, "../outside.md")

    def test_opencode_uses_project_scope_and_null_quota_is_not_zero(self):
        (self.project / ".git").mkdir()
        requests = []
        tokens = dict(input=12, output=4, reasoning=2, cache=dict(read=8, write=0))
        def get(route, project):
            requests.append(route)
            if "/usage/limits" in route:
                return dict(data=None)
            if "/session/stats" in route:
                self.assertEqual(parse_qs(urlparse(route).query)["project"], ["project-fixture"])
                return dict(data=dict(sessions=1, tokens=tokens, models=[]))
            return dict(data=[dict(id="session-fixture", projectID="project-fixture",
                                  location=dict(directory=str(project)), tokens=tokens)],
                        cursor=dict(next=None))
        result = observe(self.project, get)
        self.assertEqual(result["limits_status"], "not_reported")
        self.assertIsNone(result["limits"])
        self.assertEqual(result["stats"]["tokens"]["input"], 12)
        self.assertTrue(all("prompt" not in route for route in requests))

    def test_opencode_non_git_global_id_never_reads_global_totals(self):
        def get(route, project):
            if "/usage/limits" in route:
                return dict(data=None)
            self.assertNotIn("/session/stats", route)
            return dict(data=[dict(id="session-fixture", projectID="global", location=dict(directory=str(project)),
                                  tokens=dict(input=0, output=0, reasoning=0, cache=dict(read=0, write=0)))], cursor={})
        result = observe(self.project, get)
        self.assertIsNone(result["stats"])
        self.assertEqual(result["scope"], "directory")
        self.assertEqual(len(result["sessions"]), 1)

    def test_migration_preserves_original_and_deduplicates_records(self):
        from feedback_inbox import FeedbackInbox
        from migrate_workspace_records import migrate
        source = self.store
        source.ledger.begin("migration-call", dict(task_id="fixture", phase="unknown", attempt=1,
                                                agent="codex", model="fixture", usage_profile="fixture"))
        source.ledger.finish("migration-call", "completed", 1, [])
        FeedbackInbox(self.project).submit("Legacy feedback", "retain original")
        source.memory.append_event(actor="fixture", event_type="propose", kind="fact",
                                   payload=dict(title="Legacy fact", body="retain original"))
        before = (source.memory.events_dir / "fixture.jsonl").read_bytes()
        first = migrate(self.project, self.home)
        second = migrate(self.project, self.home)
        self.assertEqual(first["calls"]["imported"], 1)
        self.assertEqual(first["feedback"]["imported"], 1)
        self.assertEqual(first["memory"]["imported_events"], 1)
        self.assertEqual(second["calls"]["imported"], 0)
        self.assertEqual(second["memory"]["imported_events"], 0)
        self.assertEqual((source.memory.events_dir / "fixture.jsonl").read_bytes(), before)
        self.assertTrue((Path(first["archive"]) / "来源/.workbench-connector/exchange.sqlite3").is_file())


if __name__ == "__main__":
    unittest.main()
