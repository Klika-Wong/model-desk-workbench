from dataclasses import replace
import unittest

from relay_evidence import Hop, check_chain


PAIRS = [("Codex", "WorkBuddy"), ("WorkBuddy", "Codex"), ("Codex", "WorkBuddy")]


class WorkBuddyContract(unittest.TestCase):
    def setUp(self):
        self.rows = [Hop("Codex", "WorkBuddy", "w1", "A2", "B1", restarted=True),
                     Hop("WorkBuddy", "Codex", "c1", "B1", "A3"),
                     Hop("Codex", "WorkBuddy", "w2", "A3", "B2")]

    def report(self):
        return check_chain(self.rows, PAIRS, "A2", restart=True)

    def test_latest_marker_survives_relaunch(self):
        self.assertEqual(self.report()["consecutive"], 3)
        self.assertEqual(self.report()["native_verified"], 0)
        for index, stale in ((0, "A1"), (2, "A2")):
            with self.subTest(index=index):
                previous = self.rows[index]
                self.rows[index] = replace(previous, previous=stale)
                self.assertEqual(self.report()["consecutive"], index)
                self.rows[index] = previous

    def test_login_channel_and_approval_fail_closed(self):
        original = self.rows[0]
        for change in [dict(status=state) for state in ("signed_out", "not_ready", "cancelled", "timeout")] + [
                dict(attempts=2), dict(approved_once=False), dict(restarted=False), dict(manual_patch=True),
                dict(channel="desktop"), dict(channel="background"), dict(channel="cli")]:
            self.rows[0] = replace(original, **change)
            self.assertEqual(self.report()["consecutive"], 0)
            self.assertTrue(self.report()["failure"])
