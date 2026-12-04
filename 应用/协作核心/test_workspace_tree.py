"""Independent tests for Phase P1: multi-level workspace tree, rule inheritance, and file/diff viewer."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

CORE_DIR = Path(__file__).resolve().parent
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from project_connector import Exchange  # noqa: E402
from workbench_ui import create_ui_server  # noqa: E402
from workspace_tree import (  # noqa: E402
    WorkspaceTreeError,
    read_workspace_file,
    resolve_effective_rules,
    save_hash_baseline,
    scan_workspace_tree,
)


def _local_open(url: str):
    opener = build_opener(ProxyHandler({}))
    return opener.open(url, timeout=5)


class WorkspaceTreeTests(unittest.TestCase):
    def test_four_level_rule_inheritance_and_override_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hub"
            # Level 1: work vs research with distinct rules
            work_rules = root / "work" / ".workbench"
            work_rules.mkdir(parents=True)
            (work_rules / "rules.md").write_text(
                "---\nretention_days: 60\nversion_control: snapshot\n---\n工作目录统一规则\n",
                encoding="utf-8",
            )
            research_rules = root / "research" / ".workbench"
            research_rules.mkdir(parents=True)
            (research_rules / "rules.md").write_text(
                "---\nretention_days: 180\npool_isolation: false\n---\n科研目录规则\n",
                encoding="utf-8",
            )

            # Level 2 project under work, Level 3 & Level 4 subdirectories
            lvl2 = root / "work" / "site_audit"
            lvl3 = lvl2 / "analyzers"
            lvl4 = lvl3 / "deep"
            lvl4.mkdir(parents=True)
            (lvl2 / "PROJECT_CONTEXT.md").write_text("# 网站测评\n", encoding="utf-8")
            (lvl3 / ".workbench").mkdir()
            (lvl3 / ".workbench" / "rules.md").write_text(
                "---\nallowed_agents: codex, opencode\n---\n分析脚本子目录覆盖执行端\n",
                encoding="utf-8",
            )
            (lvl4 / "check.py").write_text("print('ok')\n", encoding="utf-8")

            r_research = resolve_effective_rules(root, "research")
            self.assertEqual(r_research["values"]["retention_days"], 180)
            self.assertFalse(r_research["values"]["pool_isolation"])

            r_lvl4 = resolve_effective_rules(root, "work/site_audit/analyzers/deep")
            self.assertEqual(r_lvl4["values"]["retention_days"], 60)
            self.assertEqual(r_lvl4["sources"]["retention_days"], "work/.workbench/rules.md")
            self.assertEqual(r_lvl4["values"]["version_control"], "snapshot")
            self.assertTrue(r_lvl4["values"]["is_project"])
            self.assertEqual(r_lvl4["sources"]["is_project"], "work/site_audit (PROJECT_CONTEXT.md)")
            self.assertEqual(r_lvl4["values"]["allowed_agents"], ["codex", "opencode"])
            self.assertEqual(r_lvl4["sources"]["allowed_agents"], "work/site_audit/analyzers/.workbench/rules.md")
            self.assertEqual(len(r_lvl4["notes"]), 2)

    def test_baseline_change_tracking_and_security_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "plain_ws"
            sub = root / "pkg"
            sub.mkdir(parents=True)
            (sub / "mod.py").write_text("x = 1\n", encoding="utf-8")
            (sub / "gone.md").write_text("bye\n", encoding="utf-8")
            # Sensitive files must be ignored in tree and rejected on direct read
            (sub / ".env").write_text("SECRET=1\n", encoding="utf-8")
            (sub / "api_token.py").write_text("tok='abc'\n", encoding="utf-8")

            save_hash_baseline(root, max_depth=4)
            (sub / "mod.py").write_text("x = 2\n", encoding="utf-8")
            (sub / "added.py").write_text("y = 3\n", encoding="utf-8")
            (sub / "gone.md").unlink()

            scanned = scan_workspace_tree(root, max_depth=4)
            self.assertEqual(scanned["tracking_mode"], "baseline")
            self.assertEqual(scanned["deleted_files"], ["pkg/gone.md"])
            self.assertEqual(scanned["tree"]["changed_count"], 2)

            pkg_node = next(c for c in scanned["tree"]["children"] if c["name"] == "pkg")
            names = {c["name"]: c["status"] for c in pkg_node["children"]}
            self.assertEqual(names, {"added.py": "A", "mod.py": "M"})

            for bad in ("../outside.py", "pkg/.env", "pkg/api_token.py", ".git/config"):
                with self.assertRaises(WorkspaceTreeError):
                    read_workspace_file(root, bad)

    def test_git_diff_and_http_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "git_proj"
            ui_dir = root / "工作台新界面"
            src_dir = root / "src"
            ui_dir.mkdir(parents=True)
            src_dir.mkdir(parents=True)
            (ui_dir / "index.html").write_text("<!doctype html><title>t</title>", encoding="utf-8")
            py_file = src_dir / "worker.py"
            py_file.write_text("def run():\n    return 1\n", encoding="utf-8")

            subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(root), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(root), "config", "user.name", "Tester"], check=True)
            subprocess.run(["git", "-C", str(root), "add", "src/worker.py"], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-m", "init"], check=True, capture_output=True)

            # Modify .py file after commit
            py_file.write_text("def run():\n    return 42\n", encoding="utf-8")

            ex = Exchange(root)
            server = create_ui_server(ex, host="127.0.0.1", port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                with _local_open(f"{base}/api/workbench/tree?max_depth=4") as resp:
                    tree_payload = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(tree_payload["tracking_mode"], "git")
                self.assertGreaterEqual(tree_payload["tree"]["changed_count"], 1)

                with _local_open(f"{base}/api/workbench/file?path=src/worker.py") as resp:
                    file_payload = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(file_payload["status"], "M")
                self.assertIn("-    return 1", file_payload["diff"])
                self.assertIn("+    return 42", file_payload["diff"])
                self.assertIn("def run():", file_payload["content"])

                with self.assertRaises(HTTPError) as ctx:
                    _local_open(f"{base}/api/workbench/file?path=../secret.py")
                self.assertEqual(ctx.exception.code, 400)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
