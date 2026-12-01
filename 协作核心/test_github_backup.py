"""Unit tests for whitelist-only New Workbench GitHub backup staging."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

CORE_DIR = Path(__file__).resolve().parent
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from github_backup import BackupError, push_orphan_branch, stage_clean_workbench  # noqa: E402


class GitHubBackupTests(unittest.TestCase):
    def test_whitelist_excludes_runtime_databases_archives_and_redacts_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            proj = base / "proj"
            (proj / "协作核心").mkdir(parents=True)
            (proj / "工作台新界面" / "modules").mkdir(parents=True)
            (proj / "工作台项目记录" / "归档").mkdir(parents=True)
            (proj / ".runtime" / "venv").mkdir(parents=True)
            (proj / ".workbench-connector").mkdir(parents=True)

            (proj / ".gitignore").write_text("/.runtime/\n", encoding="utf-8")
            (proj / "PROJECT_CONTEXT.md").write_text("路径 C:\\Users\\LENOVO\\Documents 测试\n", encoding="utf-8")
            (proj / "协作核心" / "app.py").write_text("x = 1\n", encoding="utf-8")
            (proj / "工作台新界面" / "index.html").write_text("<html></html>", encoding="utf-8")
            (proj / "工作台新界面" / "calendar.json").write_text("{}", encoding="utf-8")
            (proj / "工作台新界面" / "modules" / "m.js").write_text("var a=1;\n", encoding="utf-8")
            (proj / "工作台项目记录" / "总方案.md").write_text("# 方案\n", encoding="utf-8")
            (proj / "工作台项目记录" / "归档" / "old.md").write_text("private archive\n", encoding="utf-8")
            (proj / ".workbench-connector" / "exchange.sqlite3").write_bytes(b"sqlite")

            stage = base / "stage"
            res = stage_clean_workbench(proj, stage)
            paths = {f["path"] for f in res["files"]}
            self.assertIn("协作核心/app.py", paths)
            self.assertIn("工作台新界面/modules/m.js", paths)
            self.assertIn(".agents/mcp_config.example.json", paths)
            self.assertNotIn("工作台新界面/calendar.json", paths)
            self.assertFalse(any("归档" in p or ".runtime" in p or "sqlite" in p for p in paths))
            redacted = (stage / "PROJECT_CONTEXT.md").read_text(encoding="utf-8")
            self.assertIn("<USER_HOME>", redacted)
            self.assertNotIn("LENOVO", redacted)

            commit_info = push_orphan_branch(stage, "https://example.invalid/repo.git", dry_run=True)
            self.assertEqual(commit_info["branch"], "new-workbench-v2")
            self.assertEqual(len(commit_info["commit"]), 40)

    def test_secret_pattern_aborts_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            proj = base / "proj"
            (proj / "协作核心").mkdir(parents=True)
            (proj / "协作核心" / "leak.py").write_text("KEY = '" + "sk-" + ("a" * 22) + "'\n", encoding="utf-8")
            with self.assertRaises(BackupError):
                stage_clean_workbench(proj, base / "stage")


if __name__ == "__main__":
    unittest.main()
