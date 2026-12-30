from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import sqlite3
from threading import Barrier
import unittest
from unittest.mock import patch

from storage_rehearsal import Decision, Domain, Record, RecoveryRequired, example


class DomainTest(unittest.TestCase):
    def setUp(self):
        self.domain = Domain()
        self.first = Record("one", 1, "source-a", frozenset({"reader"}), "approval")
        self.second = replace(self.first, logical="two", source="source-b")

    def test_isolation_collision_formatting_and_mapping(self):
        other = Domain()
        other.write(self.first, b"ABC")
        self.assertIsNone(self.domain.read(("one", 1), "reader"))
        sample = {self.first: b"ABC", self.second: b"ABC", replace(self.first, version=2): b"abc",
                  replace(self.first, version=3): b"ABC ", replace(self.first, version=4): b"alphabet"}
        with patch("storage_rehearsal.sha256") as digest:
            digest.return_value.digest.return_value = b"collision"
            for record, body in sample.items():
                self.domain.write(record, body)
        self.assertTrue(self.domain.verify_mapping(sample))
        self.assertFalse(self.domain.verify_mapping({**sample, self.first: b"ABX"}))
        self.assertEqual(len(self.domain._objects), 4)
        self.assertTrue(other.verify_mapping({self.first: b"ABC"}))
        self.assertTrue(self.domain._objects.keys().isdisjoint(other._objects))

    def test_concurrent_identical_bytes_and_interruption(self):
        barrier = Barrier(2)

        def submit(record):
            barrier.wait()
            self.domain.write(record, b"body")
        with ThreadPoolExecutor(2) as executor:
            list(executor.map(submit, [self.first, self.second]))
        with self.assertRaises(InterruptedError):
            self.domain.write(replace(self.first, version=2), b"body", interrupt=True)
        self.assertEqual(len(self.domain._objects), 1)
        self.assertEqual(self.domain.read(("two", 1), "reader"), b"body")
        self.domain.release(("one", 1), revoke="reader")
        self.assertIsNone(self.domain.read(("one", 1), "reader"))
        self.domain.release(("one", 1), detach=True)
        self.assertEqual(self.domain.read(("two", 1), "reader"), b"body")
        self.assertEqual(self.domain.reclaimable(5, policy_allows=True), 0)
        self.domain.release(("two", 1), delete=True)
        self.assertIsNone(self.domain.read(("two", 1), "reader"))
        self.assertEqual(self.domain.reclaimable(5), 0)
        self.assertEqual(self.domain.reclaimable(5, policy_allows=True), 4)
        self.assertEqual(len(self.domain._objects), 1)

    def test_dependency_holds(self):
        for hold in (dict(fixed=True), dict(approval=None), dict(recovery=True), dict(retain_until=10)):
            domain = Domain()
            domain.write(replace(self.first, **hold), b"body")
            domain.release(("one", 1), delete=True, detach=True)
            self.assertEqual(domain.reclaimable(9, policy_allows=True), 0)
            if "retain_until" in hold:
                self.assertEqual(domain.reclaimable(10, policy_allows=True), 4)


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.timeline = example()
        self.proposal = self.timeline.propose("episode", 1, "editor", "restore earlier source")

    def test_interrupted_before_and_after_decision_and_rebuild(self):
        timeline = self.timeline
        original = timeline._log
        with self.assertRaises(InterruptedError):
            timeline.approve(self.proposal, "op", "reviewer", interrupt="before")
        self.assertEqual(timeline._log, original)
        self.assertEqual(timeline.projection()["versions"], {"episode": (2, "second")})
        with self.assertRaises(InterruptedError):
            timeline.approve(self.proposal, "op", "reviewer", interrupt="after")
        self.assertEqual(timeline._prefix, original)
        with self.assertRaises(InterruptedError):
            timeline.rebuild(full=True, interrupt=True)
        self.assertEqual(timeline._prefix, original)
        self.assertEqual(timeline.approve(self.proposal, "op", "reviewer"), 3)
        self.assertEqual(timeline.projection()["versions"], {"episode": (3, "first")})
        with self.assertRaises(ValueError):
            timeline.approve(replace(self.proposal, reason="different"), "op", "reviewer")
        self.assertTrue(timeline._log.startswith(original))
        self.assertEqual(len(timeline._log.splitlines()), 3)
        self.assertEqual([d.version for d in timeline._history["episode"]], [1, 2, 3])
        timeline.rebuild(full=True)
        self.assertEqual(timeline.projection()["count"], 1)

    def test_concurrent_newer_commit_blocks_stale_proposal(self):
        self.timeline.approve(self.proposal, "other", "reviewer")
        with self.assertRaises(ValueError):
            self.timeline.approve(self.proposal, "op", "reviewer")
        self.assertEqual(self.timeline.projection()["cursor"], 3)

    def test_invalid_evidence_no_resurrection_or_unapproved_writes(self):
        for change in (lambda t: t.revoked.add("first"), lambda t: t.must_delete.add("first"),
                       lambda t: t.invalid_evidence.add("source-a"), lambda t: t.authors.clear(),
                       lambda t: t.approvers.clear(), lambda t: setattr(t, "now", 10)):
            timeline = example()
            change(timeline)
            with self.assertRaises(ValueError):
                timeline.approve(self.proposal, "op", "reviewer")
            self.assertEqual(timeline.projection()["versions"], {"episode": (2, "second")})
            timeline.revoked.add("second")
            self.assertEqual(timeline.projection()["count"], 0)
            self.assertEqual(timeline.projection()["pinned"], [])
            self.assertEqual(timeline.projection()["search"], {})

    def test_torn_tail_unknown_action_and_old_client_block_writes(self):
        for tail in (b'{"version":', b'{"action":"unknown"}\n',
                     self.timeline._log.splitlines(keepends=True)[0].replace(b"decide-v1", b"unknown")):
            timeline = example()
            timeline._log += tail
            before = timeline._log
            with self.assertRaises(RecoveryRequired):
                timeline.approve(self.proposal, "op", "reviewer")
            self.assertEqual(timeline._log, before)
        self.timeline.compatible = False
        with self.assertRaises(RecoveryRequired):
            self.timeline.approve(self.proposal, "op", "reviewer")

    def test_incremental_full_boundary_and_fts(self):
        def hits(projection):
            with closing(sqlite3.connect(":memory:")) as db:
                db.execute("CREATE VIRTUAL TABLE search USING fts5(logical,body)")
                db.executemany("INSERT INTO search VALUES(?,?)", projection["search"].items())
                return db.execute("SELECT logical FROM search WHERE body MATCH 'A'").fetchall()

        for size in (127, 128, 129):
            target, writer = example(), example()
            for i in range(size - 1):
                writer.commit(Decision(f"op-{i}", f"other-{i}", 0, 1, "second", None,
                                       "editor", "reviewer", "filler", i % 2 == 0))
            writer.approve(self.proposal, "final", "reviewer")
            target._log = writer._log  # newly arrived complete lines
            self.assertEqual(target.rebuild(), "incremental" if size <= 128 else "full")
            incremental = target.projection()
            target.rebuild(full=True)
            rebuilt = target.projection()
            self.assertEqual(incremental, rebuilt)
            self.assertEqual(hits(incremental), hits(rebuilt))
            self.assertEqual(hits(rebuilt), [("episode",)])
            self.assertEqual(rebuilt["versions"]["episode"], (3, "first"))
            self.assertNotIn("episode", rebuilt["pinned"])
            self.assertEqual((rebuilt["count"], rebuilt["cursor"]), (size, size + 2))
