"""Synthetic authority only. No project history, real grants, network, clipboard or publication."""
from dataclasses import replace
import hashlib
import unittest

from creative_review import DENIED, Grant, ReviewGate, Scope, Snapshot, Source
from creative_sample_files import png, jpeg


def sample():
    scope = Scope("tide", "registration-1", 1, "owner", "B", "分镜", 1,
                  ("coat", "scene", "rule"), ("episode-3", 3), "为夜景列出六个分镜。")

    def row(key, version, title, role, raw=None):
        grant = Grant(scope.project, scope.registration, scope.subject, scope.recipient,
                      scope.purpose, key, version, 1, 200, read=True, share=True)
        common = dict(id=key, project=scope.project, version=version, title=title, role=role, domain="local",
                      evidence_revision=1, evidence_valid=True, expires=200, grant=grant)
        if raw is None:
            return Source(**common, stage="active")
        digest = hashlib.sha256(raw).hexdigest()
        return Source(**common, stage="已采用", identity=key, adopted_identity=key,
                      digest=digest, adopted_digest=digest, mark_revision=1)

    return Snapshot(scope, "《潮汐来信》第三集", 1, 150, (
        row("coat", 2, "红外套", "服装", png()),
        row("scene", 1, "灯塔", "场景", jpeg()),
        row("rule", 2, "灯塔只在日落后亮起。", "设定"),
        replace(row("private", 1, "受限占位", "设定"), domain="private", grant=None),
    ))


class Fixture(unittest.TestCase):
    def setUp(self):
        self.live = sample()
        self.now = 100
        self.gate = ReviewGate(lambda: self.live, clock=lambda: self.now)

    def scope(self, **changes):
        self.live = replace(self.live, scope=replace(self.live.scope, **changes))

    def change(self, index, **changes):
        rows = list(self.live.sources)
        rows[index] = replace(rows[index], **changes)
        self.live = replace(self.live, sources=tuple(rows))

    def allow(self, **changes):
        for i, row in enumerate(self.live.sources):
            if row.grant:
                self.change(i, grant=replace(row.grant, **changes))


class ReviewTests(Fixture):
    def test_default_closed_and_redacted(self):
        for gate in [ReviewGate(), ReviewGate(lambda: 1/0)]:
            self.assertEqual(gate.preview(), dict(items=[], reason=DENIED))
            for action in ("copy", "original", "preview"):
                with self.assertRaises(PermissionError):
                    gate.check(action)
        self.scope(selection=("private",))
        self.assertEqual(self.gate.preview(), dict(items=[], reason=DENIED))

    def test_only_selected_fields_and_no_task(self):
        self.scope(selection=("rule", "coat"), task=None)
        result = self.gate.preview()
        self.assertEqual([row["role"] for row in result["items"]], ["设定", "服装"])
        self.assertEqual(set(result["items"][1]), {"title", "role", "version"})
        self.assertNotIn("受限占位", str(result))
        self.assertEqual(len(self.gate.check("preview").snapshot.sources), 2)
        for action in ("copy", "original"):
            with self.assertRaises(PermissionError):
                self.gate.check(action)

    def test_grants_are_per_source_and_bound_to_context(self):
        for field, value in dict(project="other", registration="new", subject="bot", recipient="A",
                                 purpose="存档", source="other", version=3, expires=100, revision=0,
                                 read=False, share=None).items():
            with self.subTest(field=field):
                self.live = sample()
                self.change(0, grant=replace(self.live.sources[0].grant, **{field: value}))
                self.assertEqual(self.gate.preview(), dict(items=[], reason=DENIED))

    def test_expired_evidence_replacement_and_new_references(self):
        for i, changes in [(2, dict(stage="candidate")), (2, dict(stage="needs_review")),
                           (2, dict(evidence_valid=False)), (2, dict(domain="fixed")),
                           (2, dict(domain="follow")), (2, dict(expires=100)), (0, dict(mark_revision=0)),
                           (0, dict(stage="备选")), (0, dict(identity="other")), (0, dict(digest="f"*64))]:
            self.live = sample()
            self.change(i, **changes)
            self.assertEqual(self.gate.preview(), dict(items=[], reason=DENIED))

    def test_even_unchanged_text_requires_new_review(self):
        checked = self.gate.check("preview")
        self.assertTrue(self.gate.current(checked))
        self.assertFalse(ReviewGate(lambda: self.live, clock=lambda: self.now).current(checked))
        for update in [lambda: self.scope(epoch=3), lambda: self.scope(selection_revision=3),
                       lambda: self.scope(task=("episode-3", 4)), lambda: self.allow(revision=3),
                       lambda: self.change(0, mark_revision=2), lambda: self.change(2, evidence_revision=2),
                       lambda: self.scope(selection=("scene", "coat", "rule"))]:
            self.live = sample()
            update()
            self.assertFalse(self.gate.current(checked))
        self.live = sample()
        self.now = 150
        self.assertFalse(self.gate.current(checked))
