"""工单 2：流动式记忆库与共享池导入的单元测试。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import memory_flow
import pool_import
from memory_flow import MemoryFlow, MemoryFlowError
from pool_import import PoolImportError, export_to_pool, import_to_project, scan_pool_tree


class FakeClock:
    def __init__(self, start=None):
        self.current = start or datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.current

    def advance(self, days=0, seconds=0):
        self.current += timedelta(days=days, seconds=seconds)
        return self.current


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _find_node(node, name):
    for child in node.get("children", []):
        if child.get("name") == name:
            return child
        found = _find_node(child, name)
        if found is not None:
            return found
    return None


def _git(cwd, *args):
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )


class MemoryFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.project = self.base / "project"
        self.project.mkdir()
        self.clock = FakeClock()
        self.mf = MemoryFlow(self.project, clock=self.clock)

    def tearDown(self):
        self.tmp.cleanup()

    # -- 事件与索引 --------------------------------------------------------

    def test_concurrent_clients_produce_distinct_event_positions(self):
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as directory:
            def write(i):
                flow = MemoryFlow(directory)
                return flow.append_event("app" + str(i), "propose", "fact", {"title": str(i)})["seq"]

            with ThreadPoolExecutor(max_workers=4) as workers:
                positions = list(workers.map(write, range(4)))
            self.assertEqual(sorted(positions), [1, 2, 3, 4])
            self.assertEqual(MemoryFlow(directory).feed("reader")["count"], 4)

    def test_default_settings_and_jsonl_event_schema(self):
        self.assertEqual(self.mf.get_settings(), {
            "retention_days": 30,
            "version_control": "git",
            "pool_isolation": True,
        })
        self.assertTrue((self.mf.root / "settings.json").is_file())
        self.assertTrue((self.mf.root / "grants.json").is_file())
        self.assertTrue((self.mf.root / "cursors.json").is_file())

        event = self.mf.append_event(
            "codex", "capture", "fact", {"text": "第一条事实"},
            fact_time="2026-01-01",
        )
        log = self.mf.events_dir / "codex.jsonl"
        self.assertTrue(log.is_file())
        lines = log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(list(record), [
            "event_id", "seq", "ts", "scope", "entry_id", "type",
            "kind", "actor", "evidence", "fact_time", "payload",
        ])
        self.assertEqual(record["seq"], 1)
        self.assertEqual(record["type"], "capture")
        self.assertEqual(record["kind"], "fact")
        self.assertEqual(record["actor"], "codex")
        self.assertEqual(record["scope"], "project")
        self.assertEqual(record["entry_id"], event["entry_id"])
        self.assertEqual(record["payload"]["text"], "第一条事实")

    def test_jsonl_rebuild_recreates_index_and_fts(self):
        captured = self.mf.append_event("codex", "capture", "fact", {"text": "captured body"})
        entry_id = captured["entry_id"]
        self.mf.append_event(
            "codex", "propose", "fact",
            {"title": "提案标题", "body": "proposal searchable body"},
            entry_id=entry_id,
        )
        self.mf.append_event("codex", "confirm", "fact", {}, entry_id=entry_id)

        first = self.mf.rebuild_index()
        self.assertEqual(first["entries"], 1)
        self.assertTrue(self.mf.index_path.is_file())
        self.mf.index_path.unlink()

        rebuilt = self.mf.rebuild_index()
        self.assertEqual(rebuilt["entries"], 1)
        self.assertEqual(rebuilt["events"], 3)
        self.assertEqual(rebuilt["counts"]["active"], 1)

        result = self.mf.query(stage="active", q="proposal")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["entries"][0]["entry_id"], entry_id)
        self.assertEqual(result["entries"][0]["title"], "提案标题")

    def test_invalid_event_type_and_kind_rejected(self):
        with self.assertRaises(MemoryFlowError):
            self.mf.append_event("user", "bogus", "fact", {})
        with self.assertRaises(MemoryFlowError):
            self.mf.append_event("user", "capture", "bogus", {})

    # -- 单次授权 ----------------------------------------------------------

    def test_grant_is_single_use(self):
        entry_id = self.mf.append_event(
            "user", "propose", "decision", {"title": "D", "body": "do it"},
        )["entry_id"]
        grant = self.mf.issue_grant(entry_id)
        self.assertFalse(grant["used"])

        self.mf.append_event(
            "user", "confirm", "decision", {},
            entry_id=entry_id, grant_token=grant["token"],
        )
        self.assertEqual(self.mf.query(stage="active")["total"], 1)

        grants = json.loads(self.mf.grants_path.read_text(encoding="utf-8"))
        self.assertTrue(grants[grant["token"]]["used"])
        with self.assertRaises(MemoryFlowError):
            self.mf.append_event(
                "user", "confirm", "decision", {},
                entry_id=entry_id, grant_token=grant["token"],
            )

    def test_expired_grant_rejected_without_being_marked_used(self):
        entry_id = self.mf.append_event(
            "user", "propose", "decision", {"title": "D", "body": "do it"},
        )["entry_id"]
        grant = self.mf.issue_grant(entry_id, ttl_seconds=0)
        with self.assertRaises(MemoryFlowError):
            self.mf.append_event(
                "user", "confirm", "decision", {},
                entry_id=entry_id, grant_token=grant["token"],
            )
        grants = json.loads(self.mf.grants_path.read_text(encoding="utf-8"))
        self.assertFalse(grants[grant["token"]]["used"])

        fresh = self.mf.issue_grant(entry_id)
        self.mf.append_event(
            "user", "confirm", "decision", {},
            entry_id=entry_id, grant_token=fresh["token"],
        )
        self.assertEqual(self.mf.query(stage="active")["total"], 1)

    def test_grant_target_mismatch_is_rejected_without_burning(self):
        entry_id = self.mf.append_event(
            "user", "propose", "decision", {"title": "D", "body": "do it"},
        )["entry_id"]
        grant = self.mf.issue_grant("settings")
        with self.assertRaises(MemoryFlowError):
            self.mf.append_event(
                "user", "confirm", "decision", {},
                entry_id=entry_id, grant_token=grant["token"],
            )
        updated = self.mf.update_settings(
            {"retention_days": 7}, grant_token=grant["token"],
        )
        self.assertEqual(updated["retention_days"], 7)

    def test_decision_agreement_and_settings_require_grant(self):
        decision_id = self.mf.append_event(
            "user", "propose", "decision", {"title": "D", "body": "decision"},
        )["entry_id"]
        agreement_id = self.mf.append_event(
            "user", "propose", "agreement", {"title": "A", "body": "agreement"},
        )["entry_id"]

        with self.assertRaises(MemoryFlowError):
            self.mf.append_event("user", "confirm", "decision", {}, entry_id=decision_id)
        with self.assertRaises(MemoryFlowError):
            self.mf.append_event("user", "confirm", "agreement", {}, entry_id=agreement_id)
        with self.assertRaises(MemoryFlowError):
            self.mf.update_settings({"retention_days": 10})

        fact_id = self.mf.append_event(
            "user", "propose", "fact", {"title": "F", "body": "fact"},
        )["entry_id"]
        self.mf.append_event("user", "confirm", "fact", {}, entry_id=fact_id)
        self.assertEqual(self.mf.query(stage="active")["total"], 1)

    def test_supersede_and_discard_of_agreement_require_grant(self):
        entry_id = self.mf.append_event(
            "user", "propose", "agreement", {"title": "A", "body": "agreement"},
        )["entry_id"]
        grant = self.mf.issue_grant(entry_id)
        self.mf.append_event(
            "user", "confirm", "agreement", {},
            entry_id=entry_id, grant_token=grant["token"],
        )

        with self.assertRaises(MemoryFlowError):
            self.mf.append_event("user", "discard", "agreement", {}, entry_id=entry_id)
        with self.assertRaises(MemoryFlowError):
            self.mf.append_event("user", "supersede", "agreement", {}, entry_id=entry_id)

        discard_grant = self.mf.issue_grant(entry_id)
        self.mf.append_event(
            "user", "discard", "agreement", {},
            entry_id=entry_id, grant_token=discard_grant["token"],
        )
        discarded = {item["entry_id"] for item in self.mf.query(stage="discarded")["entries"]}
        self.assertIn(entry_id, discarded)

    def test_supersede_marks_entry_superseded_with_grant(self):
        entry_id = self.mf.append_event(
            "user", "propose", "decision", {"title": "D", "body": "decision"},
        )["entry_id"]
        grant = self.mf.issue_grant(entry_id)
        self.mf.append_event(
            "user", "confirm", "decision", {},
            entry_id=entry_id, grant_token=grant["token"],
        )
        supersede_grant = self.mf.issue_grant(entry_id)
        self.mf.append_event(
            "user", "supersede", "decision",
            {"superseded_by": "new-entry"},
            entry_id=entry_id, grant_token=supersede_grant["token"],
        )
        superseded = {item["entry_id"] for item in self.mf.query(stage="superseded")["entries"]}
        self.assertIn(entry_id, superseded)

    def test_update_settings_requires_single_use_grant(self):
        with self.assertRaises(MemoryFlowError):
            self.mf.update_settings({"retention_days": 10})
        grant = self.mf.issue_grant("settings")
        updated = self.mf.update_settings(
            {"retention_days": 10}, grant_token=grant["token"],
        )
        self.assertEqual(updated["retention_days"], 10)
        with self.assertRaises(MemoryFlowError):
            self.mf.update_settings(
                {"retention_days": 20}, grant_token=grant["token"],
            )
        self.assertEqual(self.mf.get_settings()["retention_days"], 10)

    # -- 有用性、证据与版本 ------------------------------------------------

    def test_retention_soft_discard_pin_exemption_and_restore(self):
        stale_id = self.mf.append_event(
            "user", "propose", "fact", {"title": "旧", "body": "old"},
        )["entry_id"]
        self.mf.append_event("user", "confirm", "fact", {}, entry_id=stale_id)

        pinned_id = self.mf.append_event(
            "user", "propose", "fact", {"title": "钉住", "body": "pinned"},
        )["entry_id"]
        self.mf.append_event("user", "confirm", "fact", {}, entry_id=pinned_id)
        self.mf.append_event("user", "pin", "fact", {}, entry_id=pinned_id)

        cited_id = self.mf.append_event(
            "user", "propose", "fact", {"title": "引用", "body": "cited"},
        )["entry_id"]
        self.mf.append_event("user", "confirm", "fact", {}, entry_id=cited_id)
        self.mf.append_event("user", "cite", "fact", {}, entry_id=cited_id)

        self.clock.advance(days=31)
        rebuilt = self.mf.rebuild_index()
        self.assertGreaterEqual(rebuilt["counts"]["discarded"], 1)

        discarded = {item["entry_id"] for item in self.mf.query(stage="discarded")["entries"]}
        active = {item["entry_id"] for item in self.mf.query(stage="active")["entries"]}
        self.assertIn(stale_id, discarded)
        self.assertNotIn(stale_id, active)
        self.assertIn(pinned_id, active)
        self.assertIn(cited_id, active)

        self.mf.append_event("user", "restore", "fact", {}, entry_id=stale_id)
        restored = {item["entry_id"] for item in self.mf.query(stage="active")["entries"]}
        self.assertIn(stale_id, restored)

    def test_evidence_sha256_change_moves_entry_to_needs_review(self):
        evidence_file = self.project / "evidence.txt"
        evidence_file.write_text("v1", encoding="utf-8")
        digest = _sha256(evidence_file)

        entry_id = self.mf.append_event(
            "user", "propose", "fact", {"title": "证据", "body": "evidence"},
        )["entry_id"]
        self.mf.append_event(
            "user", "confirm", "fact", {},
            entry_id=entry_id,
            evidence={"files": [{"path": "evidence.txt", "sha256": digest}]},
        )
        active = {item["entry_id"] for item in self.mf.query(stage="active")["entries"]}
        self.assertIn(entry_id, active)

        evidence_file.write_text("v2", encoding="utf-8")
        review = {
            item["entry_id"]: item
            for item in self.mf.query(stage="needs_review")["entries"]
        }
        self.assertIn(entry_id, review)
        self.assertIn("sha256_changed", review[entry_id]["needs_review_reason"])

        evidence_file.unlink()
        missing = {
            item["entry_id"]: item
            for item in self.mf.query(stage="needs_review")["entries"]
        }
        self.assertIn(entry_id, missing)
        self.assertIn("missing", missing[entry_id]["needs_review_reason"])

    def test_internal_git_repository_does_not_pollute_outer_repo(self):
        if not shutil.which("git"):
            self.skipTest("git is not available")
        outer = self.base / "outer"
        outer.mkdir()
        _git(outer, "init", "-q")
        (outer / ".gitignore").write_text(".workbench-memory/\n", encoding="utf-8")
        (outer / "keep.txt").write_text("keep", encoding="utf-8")
        _git(outer, "add", ".gitignore", "keep.txt")
        _git(
            outer, "-c", "user.name=Test", "-c", "user.email=test@example.com",
            "commit", "-m", "outer",
        )
        outer_head = _git(outer, "rev-parse", "HEAD").stdout.strip()

        mf = MemoryFlow(outer, clock=self.clock)
        mf.append_event("codex", "capture", "fact", {"text": "isolated"})

        self.assertTrue((mf.root / ".git").is_dir())
        self.assertEqual(_git(outer, "rev-parse", "HEAD").stdout.strip(), outer_head)
        self.assertEqual(_git(outer, "status", "--porcelain").stdout.strip(), "")
        memory_head = _git(mf.root, "rev-parse", "HEAD").stdout.strip()
        self.assertNotEqual(memory_head, outer_head)

    def test_snapshot_version_control_writes_timestamp_copies(self):
        grant = self.mf.issue_grant("settings")
        self.mf.update_settings(
            {"version_control": "snapshot"}, grant_token=grant["token"],
        )
        self.mf.append_event("user", "capture", "fact", {"text": "snapshot me"})
        snapshots = [p for p in (self.mf.root / "snapshots").iterdir() if p.is_dir()]
        self.assertGreaterEqual(len(snapshots), 1)
        self.assertTrue(any((p / "settings.json").is_file() for p in snapshots))
        self.assertTrue(any((p / "events").is_dir() for p in snapshots))

    def test_project_symlink_or_junction_is_rejected(self):
        real = self.base / "real"
        real.mkdir()
        link = self.base / "link"
        created = False
        try:
            link.symlink_to(real, target_is_directory=True)
            created = True
        except (OSError, NotImplementedError):
            pass
        if not created and os.name == "nt":
            # Windows 普通用户通常不能建 symlink，但可以建目录 junction。
            proc = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(real)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            created = proc.returncode == 0 and link.exists()
        if not created:
            self.skipTest("symlink/junction creation is not permitted")
        try:
            with self.assertRaises(MemoryFlowError):
                MemoryFlow(link)
        finally:
            try:
                if link.exists():
                    os.rmdir(link)
            except OSError:
                pass

    # -- 增量 feed ---------------------------------------------------------

    def test_agent_cursor_incremental_feed(self):
        self.mf.append_event("a", "capture", "fact", {"text": "one"})
        self.mf.append_event("a", "capture", "fact", {"text": "two"})

        first = self.mf.feed("agent-1")
        self.assertEqual(first["count"], 2)
        self.assertEqual(self.mf.feed("agent-1")["count"], 0)

        self.mf.append_event("a", "capture", "fact", {"text": "three"})
        third = self.mf.feed("agent-1")
        self.assertEqual(third["count"], 1)
        self.assertEqual(third["events"][0]["payload"]["text"], "three")

        not_advanced = self.mf.feed("agent-2", advance=False)
        self.assertEqual(not_advanced["count"], 3)
        self.assertEqual(self.mf.feed("agent-2", advance=False)["count"], 3)
        self.assertEqual(self.mf.feed("agent-2", advance=True)["count"], 3)
        self.assertEqual(self.mf.feed("agent-2")["count"], 0)

        another = MemoryFlow(self.project, clock=self.clock)
        self.assertEqual(another.feed("agent-1")["count"], 0)

    # -- 共享池 ------------------------------------------------------------

    def test_scan_pool_tree_reads_json_and_markdown_hierarchy(self):
        pool = self.base / "pool"
        (pool / "约定" / "子目录").mkdir(parents=True)
        (pool / "约定" / "one.json").write_text(
            json.dumps({"title": "One", "kind": "fact", "body": "body one"}, ensure_ascii=False),
            encoding="utf-8",
        )
        (pool / "约定" / "子目录" / "two.md").write_text(
            "---\ntitle: Two\nkind: lesson\n---\n\n# Two\nbody two\n",
            encoding="utf-8",
        )

        tree = scan_pool_tree(pool)
        self.assertEqual(tree["type"], "folder")
        folder = _find_node(tree, "约定")
        self.assertIsNotNone(folder)
        self.assertEqual(folder["type"], "folder")
        one = _find_node(tree, "one.json")
        self.assertEqual(one["type"], "entry")
        self.assertEqual(one["title"], "One")
        self.assertEqual(one["kind"], "fact")
        two = _find_node(tree, "two.md")
        self.assertEqual(two["type"], "entry")
        self.assertEqual(two["title"], "Two")
        self.assertEqual(two["kind"], "lesson")

    def test_pool_import_copies_entries_and_is_isolated(self):
        pool = self.base / "pool"
        (pool / "约定").mkdir(parents=True)
        source = pool / "约定" / "rule.json"
        source.write_text(
            json.dumps({"title": "规则", "kind": "agreement", "body": "原始内容"}, ensure_ascii=False),
            encoding="utf-8",
        )
        digest = _sha256(source)

        result = import_to_project(pool, ["约定/rule.json"], self.mf, actor="user")
        self.assertEqual(result["count"], 1)
        entry_id = result["imported"][0]["entry_id"]
        entry = next(
            item for item in self.mf.query()["entries"]
            if item["entry_id"] == entry_id
        )
        self.assertEqual(entry["stage"], "active")
        self.assertEqual(entry["body"], "原始内容")
        self.assertEqual(entry["pool_source"], {"path": "约定/rule.json", "sha256": digest})
        self.assertEqual(_sha256(source), digest)

        source.write_text(
            json.dumps({"title": "规则", "kind": "agreement", "body": "修改后的内容"}, ensure_ascii=False),
            encoding="utf-8",
        )
        entry_after = next(
            item for item in self.mf.query()["entries"]
            if item["entry_id"] == entry_id
        )
        self.assertEqual(entry_after["body"], "原始内容")
        self.assertNotEqual(entry_after["pool_source"]["sha256"], _sha256(source))

    def test_pool_import_folder_includes_nested_entries(self):
        pool = self.base / "pool"
        (pool / "A" / "B").mkdir(parents=True)
        (pool / "A" / "one.json").write_text(
            json.dumps({"title": "One", "kind": "fact", "body": "one"}, ensure_ascii=False),
            encoding="utf-8",
        )
        (pool / "A" / "B" / "two.md").write_text(
            "---\ntitle: Two\nkind: lesson\n---\n\nbody two\n",
            encoding="utf-8",
        )
        result = import_to_project(pool, ["A"], self.mf)
        self.assertEqual(result["count"], 2)
        self.assertEqual(
            {item["path"] for item in result["imported"]},
            {"A/one.json", "A/B/two.md"},
        )

    def test_pool_export_rejects_sensitive_content(self):
        pool = self.base / "pool"
        cases = [
            ("windows_path", {"title": "路径", "body": r"配置在 C:\Users\me\secret.txt"}),
            ("unix_path", {"title": "路径", "body": "配置在 /Users/alice/secret.txt"}),
            ("sk_key", {"title": "密钥", "body": "key sk-abcdefghijk"}),
            ("sk_short", {"title": "密钥", "body": "sk-test"}),
            ("api_key", {"title": "密钥", "body": "api_key: abc"}),
            ("token", {"title": "密钥", "body": "token=abc"}),
            ("password", {"title": "密钥", "body": "password: 123"}),
            ("email", {"title": "联系", "body": "mail me a@b.com"}),
        ]
        for label, entry in cases:
            with self.subTest(label=label):
                with self.assertRaises(PoolImportError):
                    export_to_pool(entry, pool, "导出")
        self.assertFalse((pool / "导出").exists())

    def test_pool_export_clean_entry_writes_hierarchy(self):
        pool = self.base / "pool"
        entry = {
            "id": "clean-1",
            "title": "干净条目",
            "kind": "fact",
            "body": "普通内容",
        }
        result = export_to_pool(entry, pool, "导出/子")
        self.assertTrue(result["ok"])
        target = pool / result["path"]
        self.assertTrue(target.is_file())
        data = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(data["title"], "干净条目")
        self.assertEqual(data["body"], "普通内容")
        self.assertEqual(data["kind"], "fact")

        with self.assertRaises(PoolImportError):
            export_to_pool(entry, pool, "../逃逸")


if __name__ == "__main__":
    unittest.main()
