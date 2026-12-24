import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from shared_memory import discover, import_selected, pinned_context
from v6_store import V6Store


class SharedMemoryTest(unittest.TestCase):
    def test_native_claude_requires_unique_project(self):
        import json
        import re
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, CLAUDE_CONFIG_DIR=folder, CODEX_HOME=folder):
            root = Path(folder)
            project = root / "A-B"
            project.mkdir()
            native = root / "projects" / re.sub(r"[^a-zA-Z0-9]", "-", str(project)) / "memory"
            native.mkdir(parents=True)
            (native/"rules.md").write_text("# Choice\nUse native notes",encoding="utf8")
            registry = root/".claude.json"
            registry.write_text(json.dumps({"projects":{project.as_posix():{}}}),encoding="utf8")
            self.assertEqual(import_selected(V6Store(project), ["@claude/rules.md"])["added"],1)
            registry.write_text(json.dumps({"projects":{project.as_posix():{},(root/"A B").as_posix():{}}}),encoding="utf8")
            self.assertEqual(discover(project), [])

    def test_merge_review_repeat_and_project_boundary(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, CODEX_HOME=folder):
            root = Path(folder)
            project = root / "project"
            project.mkdir()
            summaries = root / "memories/rollout_summaries"
            summaries.mkdir(parents=True)
            (summaries / "local.md").write_text(f"cwd: {project}\n\n# Choice\nUse A", encoding="utf8")
            (summaries / "other.md").write_text(f"cwd: {root}\n\n# Other\nWrong project", encoding="utf8")
            paths = ["CLAUDE.md", "@codex/local.md"]
            (project / paths[0]).write_text("# Choice\nUse A", encoding="utf8")
            store = V6Store(project)
            self.assertEqual({s["path"] for s in discover(project)}, set(paths))
            first = import_selected(store, paths)
            self.assertEqual((first["added"], first["duplicate"], first["review"]), (1,1,1))
            self.assertEqual(import_selected(store, paths)["duplicate"], 2)
            candidate = store.memory.query(stage="candidate")["entries"][0]
            self.assertEqual(len(candidate["payload"]["agent_sources"]), 2)
            self.assertEqual(pinned_context(store.memory), [])
            for action in ("confirm", "pin"):
                store.memory.append_event("user", action, "fact", {}, entry_id=candidate["id"])
            self.assertEqual(pinned_context(store.memory)[0]["id"], candidate["id"])
            (project / paths[0]).write_text("# Choice\nUse B", encoding="utf8")
            self.assertEqual(import_selected(store, paths)["updated"], 1)
            revision = store.memory.query(stage="candidate")["entries"][0]
            self.assertEqual(revision["payload"]["previous_import"], candidate["id"])
            self.assertEqual(pinned_context(store.memory)[0]["body"], "Use A")
            with patch.object(store.memory, "_write_index", side_effect=AssertionError("unnecessary rebuild")):
                self.assertEqual(store.memory.query(stage="active")["total"], 1)
            with self.assertRaises(ValueError):
                import_selected(store, ["@codex/other.md"])
            (project / paths[0]).write_text("-----BEGIN PRIVATE KEY-----", encoding="utf8")
            self.assertEqual(len(import_selected(store, paths)["errors"]), 1)

