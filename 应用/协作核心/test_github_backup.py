"""Unit tests for whitelist-only New Workbench GitHub backup staging."""
from __future__ import annotations

import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

CORE_DIR = Path(__file__).resolve().parent
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from github_backup import BackupError, stage_clean_workbench  # noqa: E402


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
            (proj / "PROJECT_CONTEXT.md").write_text("路径 C:\\Users\\ExampleUser\\Documents 测试\n", encoding="utf-8")
            (proj / "协作核心" / "app.py").write_text("x = 1\n", encoding="utf-8")
            (proj / "工作台新界面" / "index.html").write_text("<html></html>", encoding="utf-8")
            (proj / "工作台新界面" / "calendar.json").write_text("{}", encoding="utf-8")
            (proj / "工作台新界面" / "modules" / "m.js").write_text("var a=1;\n", encoding="utf-8")
            (proj / "工作台项目记录" / "总方案.md").write_text("# 方案\n", encoding="utf-8")
            (proj / "工作台项目记录" / "归档" / "old.md").write_text("private archive\n", encoding="utf-8")
            (proj / ".workbench-connector" / "exchange.sqlite3").write_bytes(b"sqlite")
            allowed = {
                "桌面程序/main.py", "协作核心/test_app.py", "启动新版工作台.bat",
                "工作台项目记录/README.md", "工作台新界面/styles.css",
            }
            excluded = {".agents/mcp_config.json", "协作核心/runs.sqlite3-wal",
                        "协作核心/auth.json", "协作核心/cache.zip"}
            for parent in ("", "协作核心/", "工作台新界面/modules/"):
                for directory in (".agents", ".runtime", ".model-desk", ".workbench-test",
                                  "执行批次-test", "交接包", "归档"):
                    excluded.add(f"{parent}{directory}/run.md")
            for relative in allowed | excluded:
                path = proj / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("# fixture\n", encoding="utf-8")

            stage = base / "stage"
            res = stage_clean_workbench(proj, stage)
            paths = {f["path"] for f in res["files"]}
            self.assertIn("协作核心/app.py", paths)
            self.assertIn("工作台新界面/modules/m.js", paths)
            self.assertTrue(allowed <= paths)
            self.assertTrue(paths.isdisjoint(excluded))
            self.assertFalse((stage / ".agents").exists())
            self.assertNotIn("工作台新界面/calendar.json", paths)
            self.assertFalse(any("归档" in p or ".runtime" in p or "sqlite" in p for p in paths))
            redacted = (stage / "PROJECT_CONTEXT.md").read_text(encoding="utf-8")
            self.assertIn("<USER_HOME>", redacted)
            self.assertNotIn("ExampleUser", redacted)

            self.assertEqual(paths, {p.relative_to(stage).as_posix()
                                     for p in stage.rglob("*") if p.is_file()})
            self.assertEqual(res["count"], len(paths))
            for entry in res["files"]:
                payload = (stage / entry["path"]).read_bytes()
                self.assertEqual(entry["bytes"], len(payload))
                self.assertEqual(entry["sha256"], hashlib.sha256(payload).hexdigest())

    def test_secret_pattern_aborts_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            proj = base / "proj"
            (proj / "协作核心").mkdir(parents=True)
            (proj / "PROJECT_CONTEXT.md").write_text("# fixture\n", encoding="utf-8")
            for prefix, value in (
                ("KEY = ", "sk-" + "a" * 22),
                ("API_KEY = ", "synthetic-test-secret"),
                ("Authorization: ", "Bearer " + "b" * 22),
                ("", "-----BEGIN " + "OPENSSH PRIVATE KEY-----"),
            ):
                with self.subTest(prefix=prefix):
                    (proj / "协作核心" / "leak.py").write_text(
                        f"{prefix}{value!r}\n", encoding="utf-8",
                    )
                    with self.assertRaisesRegex(BackupError, "leak.py") as raised:
                        stage_clean_workbench(proj, base / "stage")
                    self.assertNotIn(value, str(raised.exception))
                    self.assertFalse((base / "stage").exists())

    def test_refuses_project_ancestors_descendants_and_nonempty_destinations(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            proj = base / "proj"
            protected = proj / ".runtime"
            protected.mkdir(parents=True)
            existing = base / "existing"
            existing.mkdir()
            for folder in (protected, existing):
                (folder / "keep").write_bytes(b"untouched")
            for destination in (base, proj, protected, existing):
                with self.subTest(destination=destination):
                    with self.assertRaises(BackupError):
                        stage_clean_workbench(proj, destination)
            self.assertEqual((protected / "keep").read_bytes(), b"untouched")
            self.assertEqual((existing / "keep").read_bytes(), b"untouched")

    def test_refuses_destination_links_and_skips_linked_source_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            proj = base / "proj"
            outside = base / "outside"
            proj.mkdir()
            outside.mkdir()
            (outside / "keep.py").write_bytes(b"untouched")
            link = base / "alias"
            if sys.platform == "win32":
                import _winapi
                _winapi.CreateJunction(str(outside), str(link))
                _winapi.CreateJunction(str(outside), str(proj / "协作核心"))
            else:
                link.symlink_to(outside, target_is_directory=True)
                (proj / "协作核心").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(BackupError):
                stage_clean_workbench(proj, link / "stage")
            self.assertFalse((outside / "stage").exists())
            self.assertEqual(stage_clean_workbench(proj, base / "stage")["files"], [])


if __name__ == "__main__":
    unittest.main()
