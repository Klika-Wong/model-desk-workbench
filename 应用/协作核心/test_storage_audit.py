from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from storage_audit import audit, Authorization, Basis, compare, GROUPS


def sample_layouts():
    """Measure independent synthetic layouts. Never convert, copy or replace a project."""
    basis = Basis("two synthetic entries", "30d", "fixture-cutoff")
    body = "12345678" * 3072
    with TemporaryDirectory() as tmp:
        reports = []
        for layout in ("inline", "separate"):
            project = Path(tmp).resolve() / layout
            root = project / ".workbench-memory"
            (root / "events").mkdir(parents=True)
            if layout == "separate":
                (root / "bodies").mkdir()
                (root / "bodies" / "sample").write_bytes(body.encode())
            with (root / "events" / "demo.jsonl").open("w") as stream:
                for i in range(2):
                    payload = {"body": body} if layout == "inline" else {"object": "sample"}
                    stream.write(json.dumps(dict(entry_id=str(i), payload=payload, source=f"source-{i}")) + "\n")
            grant = Authorization(project, "1", GROUPS, "synthetic")
            reports.append(audit(lambda: grant))
        return compare(*(r["allocated"] for r in reports), before_basis=basis, after_basis=basis)


@unittest.skipUnless(os.name == "posix", "requires POSIX descriptor traversal")
class StorageAuditTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()
        self.root = self.project / ".workbench-memory"
        self.grant = Authorization(self.project, "1", GROUPS, "sample")

    def files(self):
        return {p.relative_to(self.project): (p.stat().st_mtime_ns, sha256(p.read_bytes()).digest())
                for p in self.project.rglob("*") if p.is_file()}

    def sample(self):
        events = self.root / "events"
        events.mkdir(parents=True)
        log = events / "a.jsonl"
        body = "虚构"
        log.write_text((json.dumps({"payload": {"body": body}}) + "\n") * 2)
        for name in ("bodies/one", "snapshots/v1/events/a.jsonl", "settings.json", "index.sqlite3",
                     "writer.sqlite3", "index.sqlite3-wal", ".git/refs/heads/main"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body if name == "bodies/one" else "x")
        os.link(self.root / "index.sqlite3", self.root / "index.sqlite3-shm")
        return log

    def test_uninitialized_and_unauthorized_do_not_create_anything(self):
        before = self.files()
        self.assertEqual(audit(lambda: self.grant)["status"], "未初始化")
        self.assertFalse(self.root.exists())
        self.assertEqual(before, self.files())
        with patch("os.open", side_effect=AssertionError):
            self.assertEqual(audit(lambda: None)["status"], "未知")

    @unittest.skipUnless(shutil.which("git"), "git unavailable")
    def test_no_writes_even_with_git_and_disposable_index(self):
        def git(*args):
            return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=self.project)
        git("init", "-q")
        log = self.sample()
        status = git("status", "--porcelain")
        before = self.files()
        real_open = os.open

        def check(name, flags, *args, **kwargs):
            self.assertFalse(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            return real_open(name, flags, *args, **kwargs)

        with patch("os.open", check), patch("sqlite3.connect", side_effect=AssertionError), \
                patch("subprocess.run", side_effect=AssertionError):
            result = audit(lambda: self.grant)
        self.assertEqual(before, self.files())
        self.assertEqual(status, git("status", "--porcelain"))
        self.assertEqual(result["status"], "已测量")
        self.assertEqual(result["embedded_utf8"], 12)
        self.assertEqual(result["logical_duplicates"], 12)
        self.assertEqual(result["logical"], log.stat().st_size + 6 + 6)
        self.assertEqual(result["allocated"], sum(p.stat().st_blocks * 512 for p in self.root.rglob("*")
                         if p.is_file() and p.name != "index.sqlite3-shm"))
        self.assertIsNone(result["estimated_reclaimable"])
        self.assertEqual(result["groups"]["auxiliary"]["files"], 2)

    def test_unknown_partial_and_link(self):
        self.sample()
        real_stat = os.stat

        def refuse(name, *args, **kwargs):
            if name == "settings.json":
                raise PermissionError()
            return real_stat(name, *args, **kwargs)
        (self.root / "bodies" / "alias").symlink_to(self.project)
        with patch("os.stat", refuse):
            result = audit(lambda: self.grant)
        self.assertEqual(result["status"], "未知")
        self.assertIsNone(result["groups"]["metadata"])
        self.assertIsNone(result["groups"]["bodies"])
        self.assertIsNone(result["allocated"])
        self.assertEqual(result["groups"]["events"]["files"], 1)

    def test_same_size_change_and_revocation_invalidate_totals(self):
        log = self.sample()
        result = audit(lambda: self.grant, between=lambda: log.write_bytes(b"x" * log.stat().st_size))
        self.assertEqual(result["status"], "请重测")
        self.assertIsNone(result["logical"])
        result = audit(lambda: self.grant, between=lambda: setattr(self, "grant", None))
        self.assertEqual(result["status"], "未知")
        self.assertEqual(result["groups"], {})

    def test_metadata_only_and_incomplete_body(self):
        log = self.sample()
        log.write_text("incomplete")
        self.assertIsNone(audit(lambda: self.grant)["logical_duplicates"])
        self.grant = replace(self.grant, groups=frozenset({"events"}), body_domain=None)
        actual_open = os.open

        def guard(name, *args, **kwargs):
            self.assertNotIn(name, {"a.jsonl", "bodies", "snapshots", ".git"})
            return actual_open(name, *args, **kwargs)
        with patch("os.open", guard):
            result = audit(lambda: self.grant)
        self.assertEqual(result["logical"], len("incomplete"))
        self.assertIsNone(result["embedded_utf8"])

    def test_mixed_protection_policies_suppress_all_duplicate_hints(self):
        log = self.sample()
        log.write_text("".join(json.dumps({"payload": {"body": "same",
                       "intake": {"domain": "sample", "policy": p}}}) + "\n"
                       for p in ("first", "second")))
        result = audit(lambda: self.grant)
        self.assertEqual(result["status"], "已测量")
        self.assertIsNone(result["logical_duplicates"])
        self.assertIsNone(result["embedded_utf8"])

    def test_independent_synthetic_layouts(self):
        result = sample_layouts()
        self.assertEqual(result["net_saved"], result["before"] - result["after"])
        self.assertIsNone(result["peak"])

    def test_negative_savings_and_unknowns(self):
        basis = Basis("demo", "30d", "t1")
        options = dict(before_basis=basis, after_basis=basis)
        report = compare(60 << 20, 62 << 20, peak=70 << 20, **options)
        self.assertEqual(report["net_saved"], -(2 << 20))
        self.assertEqual(report["extra_peak"], 10 << 20)
        self.assertIsNone(compare(None, 4, **options)["net_saved"])
        self.assertIsNone(compare(4, None, **options)["net_saved"])
        self.assertIsNone(compare(0, 4, **options)["fraction"])
        with self.assertRaises(ValueError):
            compare(4, 5, before_basis=basis, after_basis=replace(basis, cutoff="t2"))
