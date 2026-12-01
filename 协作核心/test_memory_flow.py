"""Unit tests for Ticket 2: flowing memory, single-use grants, retention,
evidence freshness, independent Git, incremental feed, and isolated pool copy.

Run with:
    .runtime\\venv\\Scripts\\python.exe -m unittest discover -s 协作核心 \
        -p "test_memory_flow.py" -v
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

CORE_DIR = Path(__file__).resolve().parent
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from memory_flow import (  # noqa: E402
    DEFAULT_SETTINGS,
    KINDS,
    MemoryFlow,
    MemoryFlowError,
)
from pool_import import (  # noqa: E402
    PoolImportError,
    export_to_pool,
    import_to_project,
    scan_pool_tree,
)

REQUIRED_EVENT_KEYS = {
    "event_id",
    "seq",
    "ts",
    "scope",
    "entry_id",
    "type",
    "kind",
    "actor",
    "evidence",
    "fact_time",
    "payload",
}


def _read_events(flow: MemoryFlow) -> list[dict]:
    events: list[dict] = []
    for path in sorted((flow.storage / "events").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                events.append(json.loads(line))
    events.sort(key=lambda item: int(item.get("seq") or 0))
    return events


def _flatten_tree(node: dict) -> list[dict]:
    leaves: list[dict] = []
    for child in node.get("children") or []:
        if child.get("type") == "directory":
            leaves.extend(_flatten_tree(child))
        else:
            leaves.append(child)
    return leaves


class Ticket2MemoryFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.project = self.base / "project"
        self.project.mkdir()

    # -- helpers -------------------------------------------------------

    def _flow_no_git(self) -> MemoryFlow:
        """Fast flow: same defaults except version_control=none."""

        storage = self.project / ".workbench-memory"
        storage.mkdir(exist_ok=True)
        (storage / "settings.json").write_text(
            json.dumps(
                {
                    "retention_days": 30,
                    "version_control": "none",
                    "pool_isolation": True,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return MemoryFlow(self.project)

    def _pool(self) -> Path:
        return self.base / "pool"

    # -- 1. defaults, JSONL shape, rebuild, FTS ------------------------

    def test_01_default_settings_jsonl_shape_and_rebuild(self) -> None:
        flow = MemoryFlow(self.project)
        self.assertEqual(flow.get_settings(), DEFAULT_SETTINGS)
        self.assertEqual(flow.get_settings()["retention_days"], 30)
        self.assertEqual(flow.get_settings()["version_control"], "git")
        self.assertTrue(flow.get_settings()["pool_isolation"])

        proposed = flow.append_event(
            "brain-a",
            "propose",
            "fact",
            {"title": "端口统一", "body": "预览服务统一使用 18771 端口"},
        )
        confirmed = flow.append_event(
            "brain-b", "confirm", "fact", entry_id=proposed["entry_id"]
        )
        self.assertEqual(proposed["seq"], 1)
        self.assertEqual(confirmed["seq"], 2)

        lines = _read_events(flow)
        self.assertEqual(len(lines), 2)
        for event in lines:
            self.assertEqual(set(event), REQUIRED_EVENT_KEYS)
            self.assertEqual(event["scope"], str(self.project))
        self.assertEqual(lines[0]["payload"]["title"], "端口统一")

        result = flow.query(stage="active", q="18771")
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["items"][0]["id"], proposed["entry_id"])
        self.assertEqual(result["items"][0]["stage"], "active")

        connection = sqlite3.connect(flow.index_db)
        try:
            fts = connection.execute(
                "SELECT name FROM sqlite_master WHERE name='entries_fts'"
            ).fetchone()
        finally:
            connection.close()
        self.assertIsNotNone(fts)

        # Deleting the whole projection must lose nothing.
        flow.index_db.unlink()
        rebuilt = flow.query(stage="active", q="18771")
        self.assertEqual(rebuilt["count"], 1)
        self.assertEqual(rebuilt["items"][0]["body"], "预览服务统一使用 18771 端口")

    # -- 2. single-use grant lifecycle ---------------------------------

    def test_02_grant_is_single_use_and_target_checked(self) -> None:
        flow = self._flow_no_git()
        proposed = flow.append_event(
            "worker", "propose", "decision", {"title": "采用方案 A"}
        )
        grant = flow.issue_grant(proposed["entry_id"], ttl_seconds=600)
        flow.append_event(
            "brain-a",
            "confirm",
            "decision",
            entry_id=proposed["entry_id"],
            grant_token=grant["token"],
        )
        record = json.loads(flow.grants_file.read_text(encoding="utf-8"))["grants"][
            grant["token"]
        ]
        self.assertTrue(record["used"])
        self.assertEqual(record["used_by"], proposed["entry_id"])

        with self.assertRaises(MemoryFlowError):
            flow.append_event(
                "brain-a",
                "confirm",
                "decision",
                entry_id=proposed["entry_id"],
                grant_token=grant["token"],
            )

        second = flow.append_event(
            "worker", "propose", "decision", {"title": "采用方案 B"}
        )
        wrong = flow.issue_grant("some-other-target")
        with self.assertRaises(MemoryFlowError):
            flow.append_event(
                "brain-a",
                "confirm",
                "decision",
                entry_id=second["entry_id"],
                grant_token=wrong["token"],
            )
        # A target mismatch must not burn the token.
        good = flow.issue_grant(second["entry_id"])
        flow.append_event(
            "brain-a",
            "confirm",
            "decision",
            entry_id=second["entry_id"],
            grant_token=good["token"],
        )

        third = flow.append_event(
            "worker", "propose", "decision", {"title": "采用方案 C"}
        )
        kind_target = flow.issue_grant("decision")
        flow.append_event(
            "brain-a",
            "confirm",
            "decision",
            entry_id=third["entry_id"],
            grant_token=kind_target["token"],
        )

        # A second MemoryFlow instance must observe the same single-use state.
        fourth = flow.append_event(
            "worker", "propose", "decision", {"title": "采用方案 D"}
        )
        cross = flow.issue_grant(fourth["entry_id"])
        other = MemoryFlow(self.project)
        other.append_event(
            "brain-b",
            "confirm",
            "decision",
            entry_id=fourth["entry_id"],
            grant_token=cross["token"],
        )
        with self.assertRaises(MemoryFlowError):
            flow.append_event(
                "brain-a",
                "confirm",
                "decision",
                entry_id=fourth["entry_id"],
                grant_token=cross["token"],
            )

    # -- 3. expiry -----------------------------------------------------

    def test_03_expired_grant_is_refused(self) -> None:
        flow = self._flow_no_git()
        t0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
        grant = flow.issue_grant("settings", ttl_seconds=60, now=t0)
        with self.assertRaises(MemoryFlowError):
            flow.update_settings(
                {"retention_days": 15},
                grant_token=grant["token"],
                now=t0 + timedelta(seconds=61),
            )
        # Before expiry the very same (still unused) token is accepted.
        updated = flow.update_settings(
            {"retention_days": 15},
            grant_token=grant["token"],
            now=t0 + timedelta(seconds=30),
        )
        self.assertEqual(updated["retention_days"], 15)

    # -- 4. settings always need a grant -------------------------------

    def test_04_settings_update_without_grant_refused_and_audited(self) -> None:
        flow = self._flow_no_git()
        with self.assertRaises(MemoryFlowError):
            flow.update_settings({"retention_days": 10})

        grant = flow.issue_grant("settings")
        updated = flow.update_settings(
            {"retention_days": 45, "version_control": "snapshot"},
            grant_token=grant["token"],
        )
        self.assertEqual(updated["retention_days"], 45)
        self.assertEqual(updated["version_control"], "snapshot")
        self.assertEqual(flow.get_settings()["retention_days"], 45)
        self.assertTrue(flow.snapshots_dir.is_dir())
        self.assertTrue(any(flow.snapshots_dir.iterdir()))

        audit = [e for e in _read_events(flow) if e["type"] == "settings_update"]
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["payload"]["settings"]["retention_days"], 45)

        with self.assertRaises(MemoryFlowError):
            flow.update_settings(
                {"retention_days": 5}, grant_token=grant["token"]
            )

    # -- 5. agreement / decision protection ----------------------------

    def test_05_agreement_and_decision_changes_need_grant(self) -> None:
        flow = self._flow_no_git()
        agreement = flow.append_event(
            "worker", "propose", "agreement", {"title": "双主脑验收"}
        )
        with self.assertRaises(MemoryFlowError):
            flow.append_event(
                "brain", "confirm", "agreement", entry_id=agreement["entry_id"]
            )
        with self.assertRaises(MemoryFlowError):
            flow.append_event(
                "brain", "discard", "agreement", entry_id=agreement["entry_id"]
            )

        decision = flow.append_event(
            "worker", "propose", "decision", {"title": "选型"}
        )
        with self.assertRaises(MemoryFlowError):
            flow.append_event(
                "brain", "supersede", "decision", entry_id=decision["entry_id"]
            )

        # fact / lesson / risk confirm is free.
        fact = flow.append_event("worker", "propose", "fact", {"title": "事实"})
        flow.append_event("brain", "confirm", "fact", entry_id=fact["entry_id"])
        self.assertEqual(flow.query(stage="active")["count"], 1)

    # -- 6. retention, pin exemption, restore --------------------------

    def test_06_thirty_day_soft_discard_and_restore(self) -> None:
        flow = self._flow_no_git()
        t0 = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
        entry = flow.append_event(
            "brain", "confirm", "lesson", {"title": "旧经验"}, now=t0
        )
        discarded = flow.query(
            stage="discarded", reference_now=t0 + timedelta(days=31)
        )
        self.assertEqual(discarded["count"], 1)
        self.assertEqual(discarded["items"][0]["id"], entry["entry_id"])

        flow.append_event(
            "user",
            "restore",
            "lesson",
            entry_id=entry["entry_id"],
            now=t0 + timedelta(days=32),
        )
        active = flow.query(stage="active", reference_now=t0 + timedelta(days=33))
        self.assertEqual(active["count"], 1)

    def test_07_pinned_and_cited_entries_survive_retention(self) -> None:
        flow = self._flow_no_git()
        t0 = datetime(2026, 10, 1, 0, 0, tzinfo=timezone.utc)
        pinned = flow.append_event(
            "brain", "confirm", "fact", {"title": "钉住事实"}, now=t0
        )
        flow.append_event(
            "user", "pin", "fact", entry_id=pinned["entry_id"], now=t0
        )
        cited = flow.append_event(
            "brain", "confirm", "lesson", {"title": "被引用经验"}, now=t0
        )
        flow.append_event(
            "worker",
            "cite",
            "lesson",
            entry_id=cited["entry_id"],
            now=t0 + timedelta(days=5),
        )
        active = flow.query(
            stage="active", reference_now=t0 + timedelta(days=90)
        )
        self.assertEqual(
            {item["id"] for item in active["items"]},
            {pinned["entry_id"], cited["entry_id"]},
        )

    # -- 7. evidence freshness -----------------------------------------

    def test_08_evidence_hash_change_marks_needs_review(self) -> None:
        source = self.project / "spec.md"
        source.write_bytes(b"v1\n")
        digest = hashlib.sha256(b"v1\n").hexdigest()
        flow = self._flow_no_git()
        flow.append_event(
            "brain",
            "confirm",
            "fact",
            {"title": "结论基于 v1"},
            evidence={"files": [{"path": "spec.md", "sha256": digest}]},
        )
        self.assertEqual(flow.query(stage="active")["count"], 1)

        source.write_bytes(b"v2 changed\n")
        self.assertEqual(flow.query(stage="active")["count"], 0)
        review = flow.query(stage="needs_review")
        self.assertEqual(review["count"], 1)
        self.assertIn("changed", review["items"][0]["review_reason"])

        missing = flow.append_event(
            "brain", "confirm", "fact", {"title": "依赖缺失文件"}
        )
        flow.append_event(
            "brain",
            "verify",
            "fact",
            entry_id=missing["entry_id"],
            evidence={"files": [{"path": "not-there.md", "sha256": digest}]},
        )
        names = {item["id"] for item in flow.query(stage="needs_review")["items"]}
        self.assertIn(missing["entry_id"], names)

    # -- 8. independent git -------------------------------------------

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_09_internal_git_repo_does_not_touch_outer_repo(self) -> None:
        subprocess.run(["git", "init", str(self.project)], check=True, capture_output=True)
        (self.project / "README.md").write_text("outer\n", encoding="utf-8")
        subprocess.run(
            [
                "git", "-C", str(self.project),
                "-c", "user.name=Outer", "-c", "user.email=outer@example.com",
                "add", "README.md",
            ],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                "git", "-C", str(self.project),
                "-c", "user.name=Outer", "-c", "user.email=outer@example.com",
                "commit", "-m", "baseline",
            ],
            check=True,
            capture_output=True,
        )
        head_before = subprocess.run(
            ["git", "-C", str(self.project), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        flow = MemoryFlow(self.project)
        flow.append_event("brain", "capture", "fact", {"title": "隔离提交"})

        storage = self.project / ".workbench-memory"
        self.assertTrue((storage / ".git").is_dir())
        top = subprocess.run(
            ["git", "-C", str(storage), "rev-parse", "--show-toplevel"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertEqual(Path(top).resolve(), storage.resolve())
        log = subprocess.run(
            ["git", "-C", str(storage), "log", "--oneline"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertGreaterEqual(len(log.splitlines()), 1)

        head_after = subprocess.run(
            ["git", "-C", str(self.project), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertEqual(head_before, head_after)

    # -- 9. incremental feed ------------------------------------------

    def test_10_feed_cursor_is_incremental(self) -> None:
        flow = self._flow_no_git()
        flow.append_event("a", "capture", "fact", {"title": "1"})
        flow.append_event("a", "capture", "fact", {"title": "2"})
        first = flow.feed("agent-opencode")
        self.assertEqual(first["count"], 2)
        self.assertEqual(first["cursor"], 2)

        flow.append_event("b", "capture", "fact", {"title": "3"})
        peek = flow.feed("agent-opencode", advance=False)
        self.assertEqual(peek["count"], 1)
        self.assertEqual(peek["events"][0]["payload"]["title"], "3")
        self.assertEqual(peek["cursor"], 2)

        advanced = flow.feed("agent-opencode")
        self.assertEqual(advanced["count"], 1)
        self.assertEqual(advanced["cursor"], 3)
        self.assertEqual(flow.feed("agent-opencode")["count"], 0)

    # -- 10. pool tree ------------------------------------------------

    def test_11_pool_tree_scans_hierarchical_json_and_md(self) -> None:
        pool = self._pool()
        (pool / "经验" / "子类").mkdir(parents=True)
        (pool / "经验" / "one.json").write_text(
            json.dumps(
                {"title": "导入教训", "kind": "lesson", "body": "复制而非引用"},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (pool / "经验" / "子类" / "two.md").write_text(
            "---\nkind: risk\ntitle: 风险清单\n---\n不要共享凭证。\n",
            encoding="utf-8",
        )
        tree = scan_pool_tree(pool)
        self.assertEqual(tree["total_entries"], 2)
        leaves = _flatten_tree(tree)
        self.assertEqual(
            {leaf["path"] for leaf in leaves},
            {"经验/one.json", "经验/子类/two.md"},
        )
        self.assertTrue(all(len(leaf["sha256"]) == 64 for leaf in leaves))

    # -- 11. copy-on-import isolation ---------------------------------

    def test_12_pool_folder_import_is_a_copy_and_uses_import_event(self) -> None:
        pool = self._pool()
        (pool / "分类" / "子类").mkdir(parents=True)
        json_file = pool / "分类" / "one.json"
        json_file.write_text(
            json.dumps(
                {"title": "文件哈希", "kind": "fact", "body": "原始正文"},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (pool / "分类" / "子类" / "two.md").write_text(
            "# 经验标题\n\n原始经验正文\n", encoding="utf-8"
        )
        flow = self._flow_no_git()
        result = import_to_project(pool, ["分类"], flow, actor="user")
        self.assertEqual(result["count"], 2)
        self.assertEqual(len(set(result["entry_ids"])), 2)

        imports = [e for e in _read_events(flow) if e["type"] == "import"]
        self.assertEqual(len(imports), 2)
        for event in imports:
            source = event["payload"]["pool_source"]
            self.assertTrue(source["path"].startswith("分类/"))
            self.assertEqual(len(source["sha256"]), 64)

        active = flow.query(stage="active")
        self.assertEqual(active["count"], 2)
        original = next(
            item for item in active["items"] if item["title"] == "文件哈希"
        )
        self.assertEqual(original["body"], "原始正文")
        self.assertEqual(original["pool_source"]["path"], "分类/one.json")

        # Mutating the pool source must never mutate the imported copy.
        json_file.write_text(
            json.dumps(
                {"title": "文件哈希", "kind": "fact", "body": "池内被改"},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        again = flow.query(stage="active")
        body = next(item for item in again["items"] if item["title"] == "文件哈希")[
            "body"
        ]
        self.assertEqual(body, "原始正文")

        with self.assertRaises(PoolImportError):
            import_to_project(pool, ["../escape"], flow)
        with self.assertRaises(PoolImportError):
            import_to_project(flow.storage_root, [], flow)

    def test_13_imported_agreement_stays_candidate(self) -> None:
        pool = self._pool()
        flow = self._flow_no_git()
        agreement = export_to_pool(
            {"kind": "agreement", "title": "跨项目约定", "body": "必须双主脑验收"},
            pool,
            "约定",
        )
        fact = export_to_pool(
            {"kind": "fact", "title": "事实条目", "body": "端口固定 18771"},
            pool,
            "事实",
        )
        import_to_project(pool, [agreement["path"], fact["path"]], flow)
        self.assertEqual(flow.query(stage="candidate")["count"], 1)
        self.assertEqual(flow.query(stage="active")["count"], 1)
        self.assertEqual(flow.query(stage="candidate")["items"][0]["kind"], "agreement")

    # -- 12. export sanitization --------------------------------------

    def test_14_export_blocks_paths_secrets_and_emails(self) -> None:
        pool = self._pool()
        bad_cases = [
            {"title": "路径", "body": "位于 C:\\Users\\LENOVO\\secret 下"},
            {"title": "路径二", "body": "位于 E:/work/private 下"},
            {"title": "路径三", "body": "位于 /Users/alice/private 下"},
            {"title": "密钥", "body": "使用 sk-abcdef123456 调用"},
            {"title": "配置", "body": "api_key=123456"},
            {"title": "配置二", "body": "token=abcdef"},
            {"title": "密码", "body": "password: hunter2"},
            {"title": "邮箱", "body": "联系 alice@example.com 处理"},
        ]
        for case in bad_cases:
            with self.subTest(case=case["title"]):
                with self.assertRaises(PoolImportError):
                    export_to_pool(case, pool, "敏感")
        self.assertEqual(list(pool.rglob("*.json")), [])

    def test_15_clean_export_writes_hierarchical_folder(self) -> None:
        pool = self._pool()
        result = export_to_pool(
            {
                "kind": "lesson",
                "title": "独立验收",
                "body": "所有执行结果都必须由非执行者复核。",
            },
            pool,
            "协作/验收",
        )
        self.assertEqual(result["folder"], "协作/验收")
        target = pool / result["path"]
        self.assertTrue(target.is_file())
        document = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(document["title"], "独立验收")
        tree = scan_pool_tree(pool)
        self.assertIn(
            result["path"], {leaf["path"] for leaf in _flatten_tree(tree)}
        )

    # -- 13. path safety ----------------------------------------------

    def test_16_linked_or_invalid_project_is_refused(self) -> None:
        with self.assertRaises(MemoryFlowError):
            MemoryFlow(self.base / "missing")
        regular_file = self.base / "not-a-dir.txt"
        regular_file.write_text("x", encoding="utf-8")
        with self.assertRaises(MemoryFlowError):
            MemoryFlow(regular_file)

        link = self.base / "linked-project"
        created = False
        if os.name == "nt":
            result = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(self.project)],
                capture_output=True,
            )
            if result.returncode == 0:
                created = True
                self.addCleanup(
                    lambda: subprocess.run(
                        ["cmd", "/c", "rmdir", str(link)],
                        capture_output=True,
                    )
                )
        if not created:
            try:
                os.symlink(self.project, link, target_is_directory=True)
                created = True
            except (OSError, NotImplementedError):
                created = False
        if not created:
            self.skipTest("symlink/junction creation is not permitted on this host")
        with self.assertRaises(MemoryFlowError):
            MemoryFlow(link)


if __name__ == "__main__":
    unittest.main()
