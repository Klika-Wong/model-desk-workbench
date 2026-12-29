import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from threading import Barrier

from reference_contract import Registration, Release, Request, example


class ReferenceContractTest(unittest.TestCase):
    def setUp(self):
        self.source, self.reader = example()
        self.target = self.reader.target
        self.fixed = self.source.attach(self.reader, version=1)
        self.follow = self.source.attach(self.reader, version=None)

    def check(self, fixed=None, follow=None):
        for key, expected in ((self.fixed, fixed), (self.follow, follow)):
            self.assertEqual(self.source.view(key, self.reader), expected)

    def publish(self):
        release = Release("v2", 1, 10, "approver")
        self.source.publish("second", 1, release)
        self.source.share(self.reader, 2)

    def test_draft_fixed_follow_half_open(self):
        self.source.clock = lambda: 0
        self.check()
        self.source.clock = lambda: 1
        with self.assertRaises(ValueError):
            self.source.publish("draft", 1, Release("draft", 1, 9, ""))
        self.check("v1", "v1")
        self.publish()
        self.check("v1", "v2")
        self.source.clock = lambda: 5
        self.check(None, "v2")
        self.source.clock = lambda: 10
        self.check()

    def test_version_revoked_or_lost_never_falls_back(self):
        self.publish()
        self.source.share(self.reader, 2, False)
        self.check("v1")
        self.source.share(self.reader, 2)
        del self.source._releases[2]
        self.check("v1")
        del self.source._releases[1]
        self.check()

    def test_detach_is_local_and_relations_have_no_body(self):
        other = self.source.attach(self.reader, version=1)
        for key in (self.fixed, self.follow):
            self.assertEqual(set(asdict(self.source._links[key])), {"source", "entry", "target", "version"})
            self.source.detach(key, self.reader)
        self.check()
        self.assertEqual(self.source.view(other, self.reader), "v1")

    def test_detach_survives_read_revocation_and_cannot_be_done_by_another_reader(self):
        other = replace(self.reader, subject="other")
        self.source.permit_reader(other)
        self.source.share(other, 1)
        self.source.detach(self.fixed, other)
        self.check("v1", "v1")
        self.source.permit_reader(self.reader, False)
        self.source.detach(self.fixed, self.reader)
        self.source.permit_reader(self.reader)
        self.check(None, "v1")
        self.source.online(self.source.owner, False)
        self.source.detach(self.follow, self.reader)
        self.source.online(self.source.owner, True)
        self.check()
        self.assertFalse(self.source._controllers)

    def test_no_inheritance_or_second_hop(self):
        for identity in (replace(self.target, physical=self.target.physical / "nested"),
                         replace(self.target, physical=self.source.owner.physical.parent)):
            self.source.register(identity)
            req = Request(identity, "reader")
            self.assertFalse(self.source.permit_reader(req))
            self.assertFalse(self.source.share(req, 1))
            self.assertIsNone(self.source.attach(req, version=1))
        with self.assertRaises(ValueError):
            self.source.publish("redirect", 1, self.source._links[self.fixed])

    def test_no_general_channels_or_implicit_grants(self):
        for subject in ("client", "sha256", "pin", "reader"):
            req = replace(self.reader, subject=subject)
            self.assertIsNone(self.source.view(self.fixed, req))
            self.source.permit_reader(req)
            self.assertIsNone(self.source.attach(req, version=1))
        for purpose in ("export", "cache", "index", "pool", "archive", "summary", "pin", "handoff"):
            self.assertIsNone(self.source.view(self.follow, replace(self.reader, purpose=purpose)))
        self.assertIsNone(self.source.view(self.fixed, replace(self.reader, action="copy")))
        self.source.permit_reader(self.reader, False)
        self.check()

    def test_deletion_restore_and_whole_revocation(self):
        self.source.delete()
        self.check()
        self.source.delete(False)
        self.check()
        self.source.share(self.reader, 1)
        self.check("v1", "v1")
        self.source.share(self.reader, None, False)
        self.check()

    def test_offline_disable_and_reuse(self):
        for project in (self.target, self.source.owner):
            self.source.online(project, False)
            self.check()
            self.source.online(project, True)
            self.check("v1", "v1")
        self.source.configure(enabled=False)
        self.check()
        self.source.configure(enabled=True)
        self.check("v1")
        self.source.configure(enabled=True, following=True)
        self.source.register(replace(self.target, generation=2))
        self.check()
        self.source.register(self.target)
        self.check()

    def test_in_flight_invalidation(self):
        def cycle():
            self.source.share(self.reader, 1, False)
            self.source.share(self.reader, 1)
        for change in (cycle, self.publish, lambda: self.source.register(
                Registration("different", 2, self.source.owner.physical))):
            self.assertIsNone(self.source.view(self.fixed, self.reader, during=change))
        self.check()

    def test_compare_and_publish(self):
        barrier = Barrier(2)

        def publish(name):
            barrier.wait()
            try:
                self.source.publish(name, 1, Release(name, 1, 8, "reviewer"))
                return name
            except ValueError:
                return None

        with ThreadPoolExecutor(2) as workers:
            winner, = filter(None, workers.map(publish, ["left", "right"]))
        self.assertEqual(self.source.publish(winner, 1, Release(winner, 1, 8, "reviewer")), 2)
        with self.assertRaises(ValueError):
            self.source.publish(winner, 1, Release("other", 1, 8, "reviewer"))
        self.check("v1")
        self.source.share(self.reader, 2)
        self.check("v1", winner)
